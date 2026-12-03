"""The LLM writes the text (Person 2, task 4). Code decides; the model only words it.

LLMWriter is a drop-in for the `write` argument of review_team / review_professor:

    write(kind, facts) -> text

For each decided action it gets the facts and NO tools, so it cannot change the action, the
target or a number. Its text then has to pass these checks (check_text):
  * every number in the text appears in the facts, and every id too;
  * a reason has the four lines, and its PROPOSED ACTION line is the one the template wrote
    (so the model cannot change what is proposed);
  * a warning names the top spender.
If a check fails, the model is down, or it answers nothing, the template text from
templates.py is used instead, so a review never fails because of the model.

Every call is logged in `writer.log` (source "llm" or "template", why, tokens, seconds), which
is what the text evaluation (task 16) counts.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from app.agent.gates import reason_missing
from app.workflow import templates

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
TOLERANCE = 0.005
ACTION_LINE = re.compile(r"^PROPOSED ACTION:.*$", re.MULTILINE | re.IGNORECASE)

SYSTEM = (
    "You write short messages for ComputeWise, a budget tool for a university lab. You get FACTS as JSON "
    "and one instruction. Use only the facts. Every number must appear in the facts: write money as a "
    "dollar amount exactly as given, never add, subtract, round, convert to percentages, or make up "
    "numbers, dates or names. Do not change the decision, and do not promise anything. Plain words, no "
    "markdown, no greeting."
)
WARNING_INSTRUCTION = (
    "Write a warning to the team in 2 or 3 sentences. Say that its budget is projected to run out, when, "
    "and name the biggest spenders from top_drivers."
)
REASON_INSTRUCTION = (
    "Write the reason as exactly four lines that start with ISSUE:, EVIDENCE:, PROPOSED ACTION: and "
    "IF IGNORED:. Copy the PROPOSED ACTION line exactly as it is given here:\n{action}"
)


# ------------------------------------------------------------------------------ the checks
def _numbers_in(value: Any, out: set[float]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        out.add(float(value))
        out.add(round(float(value), 2))
    elif isinstance(value, str):
        out.update(float(n.replace(",", "")) for n in NUMBER.findall(UUID.sub(" ", value)))
    elif isinstance(value, dict):
        for v in value.values():
            _numbers_in(v, out)
    elif isinstance(value, (list, tuple)):
        for v in value:
            _numbers_in(v, out)


def check_text(kind: str, facts: dict, text: str, expected_action: str | None = None) -> list[str]:
    """What is wrong with the text, as short messages. An empty list means it passes."""
    problems: list[str] = []
    if not (text or "").strip():
        return ["empty text"]
    allowed: set[float] = set()
    _numbers_in(facts, allowed)
    for n in NUMBER.findall(UUID.sub(" ", text)):
        value = float(n.replace(",", ""))
        if not any(abs(value - a) <= TOLERANCE for a in allowed):
            problems.append(f"number not in the facts: {n}")
    facts_text = json.dumps(facts, default=str)
    for u in UUID.findall(text):
        if u.lower() not in facts_text.lower():
            problems.append(f"id not in the facts: {u}")
    if kind == "warn_user":
        drivers = facts.get("top_drivers") or []
        if drivers and drivers[0]["label"].lower() not in text.lower():
            problems.append(f"the top spender is not named: {drivers[0]['label']}")
    else:
        missing = reason_missing(text)
        if missing:
            problems.append(f"missing lines: {', '.join(missing)}")
        elif expected_action is not None:
            m = ACTION_LINE.search(text)
            if not m or " ".join(m.group(0).split()) != " ".join(expected_action.split()):
                problems.append("the PROPOSED ACTION line was changed")
    return problems


# ------------------------------------------------------------------------------ the writer
class LLMWriter:
    def __init__(self, llm: Any = None, fallback=templates.write):
        self._llm = llm
        self.fallback = fallback
        self.log: list[dict] = []

    @property
    def llm(self):
        if self._llm is None:
            from app.agent.llm import LLM

            self._llm = LLM(use_cache=False)  # a live run never reuses an old reply
        return self._llm

    def __call__(self, kind: str, facts: dict) -> str:
        template = self.fallback(kind, facts)
        expected = None
        if kind == "warn_user":
            instruction = WARNING_INSTRUCTION
        else:
            m = ACTION_LINE.search(template)
            expected = m.group(0) if m else None
            instruction = REASON_INSTRUCTION.format(action=expected or "")
        entry = {"kind": kind, "source": "template", "why": None, "tokens": 0, "seconds": 0.0, "text": template}
        start = time.time()
        try:
            reply = self.llm.chat(
                [{"role": "system", "content": SYSTEM},
                 {"role": "user", "content": f"{instruction}\n\nFACTS:\n{json.dumps(facts, default=str, indent=1)}"}])
            text = (reply.get("content") or "").strip()
            entry["tokens"] = (reply.get("usage") or {}).get("total_tokens", 0)
            problems = check_text(kind, facts, text, expected)
            if problems:
                entry["why"] = "number_check" if all(p.startswith(("number", "id")) for p in problems) else "format_check"
                entry["problems"] = problems
            else:
                entry.update(source="llm", text=text)
        except Exception as exc:  # the model being down must never stop a review
            entry["why"] = f"llm_error: {type(exc).__name__}"
        entry["seconds"] = round(time.time() - start, 2)
        self.log.append(entry)
        return entry["text"]

    def stats(self) -> dict:
        """How often the model's text was used, and why the template was used otherwise."""
        total = len(self.log)
        used = sum(1 for e in self.log if e["source"] == "llm")
        why: dict[str, int] = {}
        for e in self.log:
            if e["why"]:
                why[e["why"]] = why.get(e["why"], 0) + 1
        return {"calls": total, "llm_used": used, "template_used": total - used,
                "llm_pass_rate": round(used / total, 3) if total else None, "fallback_reasons": why,
                "tokens": sum(e["tokens"] for e in self.log)}
