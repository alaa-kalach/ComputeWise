"""The LLM's short summary at the top of "Last week" (task 7), also used in the weekly emails.

Code computes the report (reports.weekly_report); the model only words it. It gets the
report's numbers as FACTS, with names instead of ids, and no tools. v2 (Dec 4): it never writes
a number itself; it writes placeholders such as {total.this_week_usd} and code fills in the
values (app/workflow/placeholders.py, the same as the workflow's warnings). Its raw text must pass
check_raw (no digit or number word of its own, no unknown placeholder, no change described in
the wrong direction, no id) and the filled text must be short enough. If a check fails, the
model is down, or it answers nothing, there is NO summary (text None) and the report is shown
without one: a wrong number in a summary is worse than no summary.

    result = summarize(report, audience="department", team_names={...})
    result.text      # the summary, or None
    result.why       # None, "placeholder_check", "format_check", "empty" or "llm_error: ..."
    result.raw       # the model's reply before filling, kept for the text evaluation (task 16)
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.workflow import placeholders
from app.workflow.writer import NUMBER, TOLERANCE, UUID, _numbers_in

AUDIENCES = ("department", "professor")
MAX_CHARS = 700

SYSTEM = (
    "You write the short weekly spending summary for ComputeWise, a budget tool for a university lab. "
    "You get FACTS as JSON and a list of PLACEHOLDERS. Use only the facts. " + placeholders.RULES + " "
    "Never add, subtract, compare by your own arithmetic, or make up numbers, dates or names. "
    "Never decide yourself who spent the most or changed the most: the lists are already sorted by code from "
    "the highest spend to the lowest (spend_rank 1 is the highest), and most_increased and most_decreased "
    "name the biggest rise and the biggest drop. Never write an id. Write only about spending: "
    "never mention proposals, warnings, alerts or decisions, which are listed separately with their own "
    "counts. Plain words, no markdown, no lists, no greeting, no advice."
)
INSTRUCTION = {
    "department": (
        "Write 2 to 4 sentences for the department admin about last week's spending: the total and how it "
        "changed, and which professors spent the most or changed the most."
    ),
    "professor": (
        "Write 2 to 4 sentences for the professor about his teams' spending last week: his total and how it "
        "changed, and which teams spent the most or changed the most."
    ),
}


@dataclass
class SummaryResult:
    text: str | None
    why: str | None = None  # why there is no summary
    problems: list[str] = field(default_factory=list)
    raw: str | None = None  # the model's reply before the placeholders were filled
    tokens: int = 0
    seconds: float = 0.0

    @property
    def source(self) -> str:
        return "llm" if self.text else "none"


def build_facts(report: dict, audience: str, team_names: dict[str, str] | None = None) -> dict:
    """The report as the model sees it: names, not ids, and only what the summary may use."""
    if audience not in AUDIENCES:
        raise ValueError(f"unknown audience: {audience}")
    names = team_names or {}
    start = date.fromisoformat(report["week_start"])
    professors = [
        {
            "name": r.get("professor_name") or "Unnamed professor",
            "this_week_usd": r["this_week_usd"],
            "week_before_usd": r["last_week_usd"],
            "change_pct": r["change_pct"],
            "billed_usd": r["billable_usd"],
            "own_account_usd": r["observed_usd"],
            "teams": [
                {
                    "name": names.get(str(t["team_id"])) or "Unassigned",
                    "this_week_usd": t["this_week_usd"],
                    "week_before_usd": t["last_week_usd"],
                    "change_pct": t["change_pct"],
                }
                for t in r["teams"]
                if t["this_week_usd"] or t["last_week_usd"]
            ],
        }
        for r in report["rows"]
    ]
    facts: dict[str, Any] = {
        "week": {"from": start.isoformat(), "to": (start + timedelta(days=6)).isoformat()},
        "total": {
            "this_week_usd": report["totals"]["this_week_usd"],
            "week_before_usd": report["totals"]["last_week_usd"],
            "change_pct": report["totals"]["change_pct"],
        },
    }
    # No proposal counts: the report counts the proposals MADE that week, which the model read as
    # "none waiting" when an older one still was. The page and the email list proposals themselves.
    # Code ranks; the model only reads the ranking. Asked to find the highest of 32 unsorted
    # professors, it named the second one in 3 of 4 department summaries (task 16, Dec 4).
    if audience == "department":
        facts["professors"] = _ranked(professors)
        for p in facts["professors"]:
            p["teams"] = _ranked(p["teams"])
        facts.update(_extremes(facts["professors"]))
    else:
        facts["teams"] = _ranked(professors[0]["teams"] if professors else [])
        facts.update(_extremes(facts["teams"]))
    return facts


def _ranked(rows: list[dict]) -> list[dict]:
    """Highest spend first, each with its spend_rank (1 = highest). Ties keep the name order."""
    rows = sorted(rows, key=lambda r: (-r["this_week_usd"], r["name"]))
    return [{"spend_rank": i, **r} for i, r in enumerate(rows, start=1)]


def _extremes(rows: list[dict]) -> dict:
    """The biggest rise and the biggest drop in percent, worked out by code (None if there is none)."""
    changed = [r for r in rows if r.get("change_pct") is not None]
    up = max((r for r in changed if r["change_pct"] > 0), key=lambda r: r["change_pct"], default=None)
    down = min((r for r in changed if r["change_pct"] < 0), key=lambda r: r["change_pct"], default=None)
    pick = lambda r: {"name": r["name"], "change_pct": r["change_pct"]} if r else None  # noqa: E731
    return {"most_increased": pick(up), "most_decreased": pick(down)}


def check_summary(facts: dict, text: str) -> list[str]:
    """What is wrong with the summary, as short messages. An empty list means it passes."""
    if not (text or "").strip():
        return ["empty text"]
    problems: list[str] = []
    allowed: set[float] = set()
    _numbers_in(facts, allowed)
    for u in UUID.findall(text):
        problems.append(f"id in the text: {u}")
    for n in NUMBER.findall(UUID.sub(" ", text)):
        value = float(n.replace(",", ""))
        if not any(abs(value - a) <= TOLERANCE for a in allowed):
            problems.append(f"number not in the facts: {n}")
    if len(text) > MAX_CHARS:
        problems.append(f"too long: {len(text)} characters")
    return problems


def summarize(report: dict, audience: str, team_names: dict[str, str] | None = None, llm: Any = None) -> SummaryResult:
    """Ask the model for the summary and check it. Never raises: a failure is text=None."""
    facts = build_facts(report, audience, team_names)
    if not report["rows"] or not (facts["total"]["this_week_usd"] or facts["total"]["week_before_usd"]):
        return SummaryResult(text=None, why="no spend")  # nothing to summarize, no model call
    start = time.time()
    result = SummaryResult(text=None)
    try:
        if llm is None:
            from app.agent.llm import LLM

            llm = LLM(use_cache=False, max_attempts=2)  # shown on a page: fail fast, no summary
        reply = llm.chat([
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"{INSTRUCTION[audience]}\n\nFACTS:\n{json.dumps(facts, default=str, indent=1)}"
                                        f"\n\nPLACEHOLDERS:\n{placeholders.placeholder_list(facts)}"},
        ])
        raw = (reply.get("content") or "").strip()
        result.raw = raw or None
        result.tokens = (reply.get("usage") or {}).get("total_tokens", 0)
        if not raw:
            result.why = "empty"
        elif problems := placeholders.check_raw(facts, raw):
            result.problems, result.why = problems, "placeholder_check"
        else:
            text = placeholders.fill(facts, raw)
            if len(text) > MAX_CHARS:
                result.problems, result.why = [f"too long: {len(text)} characters"], "format_check"
            else:
                result.text = text
    except Exception as exc:  # the model being down must never break the report
        result.why = f"llm_error: {type(exc).__name__}"
    result.seconds = round(time.time() - start, 2)
    return result
