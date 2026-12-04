"""Task 16, part 1: make the LLM write its texts many times and measure the number check.

Two kinds of LLM text exist in ComputeWise:

  explanations  the warning to a team and the four-line reason of each proposal, written by
                app/workflow/writer.py (Person 2, task 4). If its text fails a check, the template
                text is used instead.
  summaries     the 2-4 sentences at the top of "Last week's report" and in the weekly emails,
                written by app/insight/weekly_summary.py (task 7). If its text fails a check, the
                report is shown without a summary.

Since v2 (Dec 4) the model writes placeholders and code fills in every number
(app/workflow/placeholders.py). "failed because" is then placeholder_check (a number or number
word of its own, an unknown placeholder, a change in the wrong direction) or format_check (four
lines, action line, top spender, length). v1 results (the model wrote the numbers) are kept in
evaluation/results/text_eval_v1_numbers.json.

This script asks the model for both, keeps every text with the facts it was written from, and
counts how often the text passed. Nothing is written to any database: the explanations run on
the simulated scenarios, and the summaries only READ the scale database (the session is rolled
back).

Run from the repo root, after `python -m scripts.seed_scale --reset` in backend/:

    export OPENAI_API_KEY=...
    PYTHONPATH=.:backend python -m evaluation.text.collect_texts --runs 3

Writes:
    evaluation/results/text_texts.json   every text: kind, facts, text, passed, why
    evaluation/results/text_eval.json    pass rate per source and kind, fallback reasons, tokens
Replies are cached in evaluation/text/llm_cache.json (a rerun is free); --fresh asks again.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RESULTS = ROOT / "evaluation" / "results"
TEXTS_FILE = RESULTS / "text_texts.json"
EVAL_FILE = RESULTS / "text_eval.json"
TODAY = date(2026, 12, 4)  # the scale seed's fixed today

KIND_LABEL = {
    "warn_user": "Warning to a team",
    "propose_pod_stop": "Reason: stop an idle pod",
    "propose_key_disable": "Reason: disable a key",
    "propose_budget_change": "Reason: move budget between teams",
    "escalate_to_department": "Reason: department escalation",
    "summary_department": "Weekly summary for the department",
    "summary_professor": "Weekly summary for a professor",
}


class Tagged:
    """One cache tag per run, so 3 runs give 3 independent sets of replies (like run_eval.py)."""

    def __init__(self, llm, tag: str):
        self.llm, self.tag = llm, tag

    def chat(self, messages, tools=None, cache_tag=""):
        return self.llm.chat(messages, tools, cache_tag=self.tag)


# ------------------------------------------------------------------------------ explanations
def collect_explanations(llm, runs: int) -> list[dict]:
    """Run the workflow with the LLM writer on every scenario; keep each text with its facts."""
    from app.workflow.server_review import solve
    from app.workflow.writer import LLMWriter
    from evaluation.world.sim_server import SimServer
    from evaluation.world.world import load_all

    class KeepingWriter(LLMWriter):
        """The real writer, plus the facts and the template text saved next to each log entry."""

        def __call__(self, kind: str, facts: dict) -> str:
            text = super().__call__(kind, facts)
            self.log[-1]["facts"] = facts
            self.log[-1]["template_text"] = self.fallback(kind, facts)
            return text

    out: list[dict] = []
    scenarios = load_all()
    for k in range(1, runs + 1):
        for s in scenarios:
            writer = KeepingWriter(Tagged(llm, f"text-workflow-r{k}"))
            solve(SimServer(s), s, write=writer)
            for e in writer.log:
                out.append({
                    "source": "explanation", "kind": e["kind"], "run": k, "case": s["id"],
                    "passed": e["source"] == "llm", "why": e["why"], "problems": e.get("problems", []),
                    "tokens": e["tokens"], "seconds": e["seconds"],
                    "text": e["text"] if e["source"] == "llm" else None,
                    "raw": e.get("raw"),  # the model's reply before the placeholders were filled
                    "template_text": e["template_text"], "facts": e["facts"],
                })
        print(f"  explanations run {k}: {sum(r['run'] == k for r in out)} texts")
    return out


# ------------------------------------------------------------------------------ summaries
def week_starts(weeks: int) -> list[date]:
    """The Mondays of the last `weeks` full weeks before today."""
    this_monday = TODAY - timedelta(days=TODAY.weekday())
    return [this_monday - timedelta(days=7 * i) for i in range(weeks, 0, -1)]


def collect_summaries(llm, runs: int, weeks: int, db_url: str) -> list[dict]:
    """The weekly summary for the department and every professor, read from the scale database."""
    from sqlalchemy import create_engine
    from sqlmodel import Session, select

    from app.insight.summary_store import report_for
    from app.insight.weekly_summary import build_facts, summarize
    from app.models import Department, Professor, User

    url = db_url.replace("postgresql://", "postgresql+psycopg://", 1) if db_url.startswith("postgresql://") else db_url
    out: list[dict] = []
    with Session(create_engine(url)) as session:
        owners = [("department", d.id, d.name) for d in session.exec(select(Department)).all()]
        for p in session.exec(select(Professor).where(Professor.removed_at.is_(None))).all():  # type: ignore[union-attr]
            owners.append(("professor", p.id, session.get(User, p.user_id).name))
        for k in range(1, runs + 1):
            for week in week_starts(weeks):
                for audience, owner_id, owner_name in owners:
                    report, names = report_for(session, week, audience, owner_id)
                    result = summarize(report, audience, names, llm=Tagged(llm, f"text-summary-r{k}"))
                    if result.why == "no spend":
                        continue  # no model call: nothing to summarize
                    out.append({
                        "source": "summary", "kind": f"summary_{audience}", "run": k,
                        "case": f"{audience}:{owner_name}:{week.isoformat()}",
                        "passed": result.text is not None, "why": result.why,
                        "problems": result.problems, "tokens": result.tokens, "seconds": result.seconds,
                        "text": result.text, "raw": getattr(result, "raw", None), "template_text": None,
                        "facts": build_facts(report, audience, names),
                    })
            print(f"  summaries run {k}: {sum(r['run'] == k for r in out)} texts")
        session.rollback()  # read only
    return out


# ------------------------------------------------------------------------------ numbers
def stats(texts: list[dict]) -> dict:
    """Number-check pass rate per source and per kind, and why texts failed."""
    def block(rows: list[dict]) -> dict:
        n = len(rows)
        passed = sum(r["passed"] for r in rows)
        why: dict[str, int] = defaultdict(int)
        for r in rows:
            if not r["passed"]:
                why[r["why"] or "unknown"] += 1
        per_run = defaultdict(lambda: [0, 0])
        for r in rows:
            per_run[r["run"]][0] += r["passed"]
            per_run[r["run"]][1] += 1
        return {"texts": n, "passed": passed, "pass_rate": round(passed / n, 3) if n else None,
                "pass_rate_per_run": [round(p / t, 3) for _, (p, t) in sorted(per_run.items())],
                "failed_because": dict(why), "tokens": sum(r["tokens"] for r in rows)}

    out = {"all": block(texts), "by_source": {}, "by_kind": {}}
    for src in sorted({t["source"] for t in texts}):
        out["by_source"][src] = block([t for t in texts if t["source"] == src])
    for kind in sorted({t["kind"] for t in texts}):
        out["by_kind"][kind] = block([t for t in texts if t["kind"] == kind])
    return out


def print_report(s: dict) -> None:
    print(f"\n{'':40} {'texts':>6} {'passed':>7} {'rate':>6}  failed because")
    rows = [("ALL", s["all"])] + [(k, v) for k, v in s["by_source"].items()] + \
           [("  " + KIND_LABEL.get(k, k), v) for k, v in s["by_kind"].items()]
    for name, b in rows:
        rate = f"{b['pass_rate']:.1%}" if b["pass_rate"] is not None else "-"
        print(f"{name:40} {b['texts']:>6} {b['passed']:>7} {rate:>6}  {b['failed_because'] or ''}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Task 16: collect the LLM's texts and measure the number check.")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--weeks", type=int, default=2, help="weeks of weekly summaries (default: the last 2)")
    p.add_argument("--only", choices=["explanations", "summaries"], default=None)
    p.add_argument("--fresh", action="store_true", help="ignore the reply cache")
    args = p.parse_args(argv)

    from dotenv import dotenv_values
    env = {**dotenv_values(ROOT / ".env"), **dotenv_values(ROOT / "backend" / ".env"), **os.environ}
    scale_url = env.get("SCALE_DATABASE_URL")
    if args.only != "explanations" and not scale_url:
        print("SCALE_DATABASE_URL is not set: the summaries read the scale database.", file=sys.stderr)
        return 2

    from app.agent.llm import LLM
    llm = LLM(use_cache=not args.fresh, cache_file=str(HERE / "llm_cache.json"))

    texts: list[dict] = []
    if args.only != "summaries":
        print("explanations (workflow LLM writer, every scenario):")
        texts += collect_explanations(llm, args.runs)
    if args.only != "explanations":
        print("weekly summaries (scale database, read only):")
        texts += collect_summaries(llm, args.runs, args.weeks, scale_url)

    s = stats(texts)
    print_report(s)
    print(f"\nmodel {llm.model}, calls {llm.usage['calls']} ({llm.usage['cached_calls']} cached)")
    RESULTS.mkdir(exist_ok=True)
    TEXTS_FILE.write_text(json.dumps(texts, indent=1, default=str) + "\n")
    EVAL_FILE.write_text(json.dumps({"model": llm.model, "runs": args.runs, "weeks": args.weeks,
                                     "stats": s}, indent=1) + "\n")
    print(f"saved {TEXTS_FILE.relative_to(ROOT)} and {EVAL_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
