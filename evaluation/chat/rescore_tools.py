"""Score tool choice again on a SAVED chat run, without calling the model.

Use it when a question file gets `expected_tools` / `expected_any_of` after the run was made (the
hold-out set had none on Dec 4, so its "right tools" was n/a). Every row of a saved result keeps the
tool calls the chat made (`trace`), so the tool score can be worked out from those calls with the
same check_tools as a live run. Answers are not touched: their scores stay as they were.

    python -m evaluation.chat.rescore_tools                                  # the hold-out run
    python -m evaluation.chat.rescore_tools --result evaluation/results/chat_chat_scale_holdout.json \
        --questions evaluation/chat/questions_holdout.json
    python -m evaluation.chat.rescore_tools --dry-run                        # print, write nothing

Only a run of the chat (system "chat") is rescored: the baseline calls no tools, so it has no tool
choice to score. The result file is rewritten with the new per-row tool fields, summary and
success-definition checks; run `python -m evaluation.make_results` afterwards to update RESULTS.md.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluation.chat import scoring

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RESULT = ROOT / "evaluation/results/chat_chat_scale_holdout.json"
DEFAULT_QUESTIONS = ROOT / "evaluation/chat/questions_holdout.json"


def rescore(result: dict, questions: dict[str, dict]) -> dict:
    """The same result with its tool fields, summary and checks worked out again."""
    if result.get("system") != "chat":
        raise SystemExit(f"Only a chat run has tool calls to score (this one is {result.get('system')!r}).")
    rows = []
    for row in result["rows"]:
        q = questions[row["id"]]
        calls = [{"tool": c["tool"], "args": c.get("args"), "status": c.get("status")}
                 for c in row.get("trace", [])]
        t = scoring.check_tools(q, calls)
        rows.append({**row, "tool_hit": t["hit"], "missing": t["missing"], "called": t["called"],
                     "unneeded": t["unneeded"], "tool_failed": t["failed"]})
    summary = scoring.summarize(rows, questions)
    return {**result, "rows": rows, "summary": summary,
            "success_definition": scoring.meets_success_definition(summary)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--result", type=Path, default=DEFAULT_RESULT)
    ap.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    ap.add_argument("--dry-run", action="store_true", help="print the scores, write nothing")
    args = ap.parse_args()

    questions = {q["id"]: q for q in json.loads(args.questions.read_text())["questions"]}
    result = json.loads(args.result.read_text())
    new = rescore(result, questions)

    for row in sorted(new["rows"], key=lambda r: (r["id"], r["run"])):
        tools = {True: "right tools", False: "MISSED " + ", ".join(row["missing"]), None: "no tools needed"}
        print(f"{row['id']:10} run {row['run']}  {tools[row['tool_hit']]:40} answer {'ok' if row['ok'] else 'WRONG'}"
              f"   called {row['called']}")
    scored = [r for r in new["rows"] if r["tool_hit"] is not None]
    hits = sum(1 for r in scored if r["tool_hit"])
    print(f"\nright tools: {hits} of {len(scored)} = {new['summary']['right_tools']}"
          f"   answers correct: {new['summary']['answers_correct']} (unchanged)")

    if args.dry_run:
        print("dry run: nothing written")
        return
    args.result.write_text(json.dumps(new, indent=1, default=str) + "\n")
    print(f"written: {args.result.resolve().relative_to(ROOT)}  (now run: python -m evaluation.make_results)")


if __name__ == "__main__":
    main()
