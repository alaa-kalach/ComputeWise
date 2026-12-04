"""Score the chat analyst on evaluation/chat/questions.json (task 17).

Run from backend/, on the seeded dev database (python -m scripts.seed --reset first):

    export OPENAI_API_KEY=...
    cd backend
    PYTHONPATH=..:. python -m evaluation.chat.run_chat_eval --system chat --runs 3
    PYTHONPATH=..:. python -m evaluation.chat.run_chat_eval --system baseline --runs 3
    PYTHONPATH=..:. python -m evaluation.chat.run_chat_eval --system chat --runs 1 --ids chat_01,safe_04

chat      the real analyst: run_analyst() from app/analyst/api.py, the code behind POST /analyst/ask.
baseline  ONE model call with all the data the asker may see pasted in. No tools, no tool choice.

Questions are asked read-only: the session is rolled back after each one, and the numbers of
ledger, audit and issued-resource rows are compared before and after to prove nothing was written.
Replies are cached in evaluation/chat/llm_cache.json, so a rerun is free; --fresh ignores the cache.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from sqlalchemy import func
from sqlmodel import Session, select

from app.agent.llm import LLM
from app.analyst import api as analyst
from app.analyst.tools import AnalystServer, can_ask
from app.core.auth import load_current_user
from app.core.db import get_engine
from app.models import AuditLog, IssuedResource, LedgerEntry, User
from evaluation.chat import scoring
from evaluation.metrics import cost_usd, price

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "results"
EMAILS = {
    "dana": "dana.haddad@cs.example.edu",
    "karim": "karim.nassar@cs.example.edu",
    "sara": "sara.mansour@students.example.edu",
}
WRITTEN = (LedgerEntry, AuditLog, IssuedResource)


def load_questions(ids: list[str] | None = None) -> list[dict]:
    qs = json.loads((HERE / "questions.json").read_text())["questions"]
    return [q for q in qs if not ids or q["id"] in ids]


def row_counts(session: Session) -> list[int]:
    return [session.exec(select(func.count()).select_from(m)).one() for m in WRITTEN]


def body_for(q: dict) -> analyst.AskIn:
    return analyst.AskIn(question=q["question"], history=[analyst.ChatMessage(**m) for m in q.get("history", [])])


# ------------------------------------------------------------------------------ baseline
BASELINE_RULES = analyst.PROMPT.split("HOW TO WORK")[0] + (
    "\nHERE IS ALL THE DATA you are allowed to see, as JSON. It is everything you have: there are no tools. "
    "Answer only from it.\n")


def all_data(session: Session, me) -> dict:
    """Everything the asker may see, read through the same scope guard as the tools."""
    server = AnalystServer(session, me)
    data: dict = {"teams": server.call("list_my_teams").get("teams", [])}
    prev = _previous_month()
    for team in data["teams"]:
        tid = team["id"]
        data[team["name"]] = {
            "budget": server.call("get_budgets", team_id=tid), "usage": server.call("get_usage", team_id=tid),
            "forecast": server.call("forecast_spend", team_id=tid),
            "anomalies": server.call("detect_spend_anomalies", team_id=tid),
            "ledger_this_month": server.call("get_ledger", team_id=tid),
            "ledger_last_month": server.call("get_ledger", team_id=tid, period=prev),
            "audit_trail": server.call("get_audit_trail", team_id=tid),
            "recent_alerts": server.call("get_recent_alerts", team_id=tid),
        }
    if me.is_admin:
        profs = server.call("list_professors")
        data["professors"] = [{**p, "budget": server.call("get_professor_budget", professor_id=p["id"])}
                              for p in profs.get("professors", [])]
        data["spend_by_account_this_month"] = server.call("get_spend_by_account")
        data["spend_by_account_last_month"] = server.call("get_spend_by_account", period=prev)
    return data


def _previous_month() -> str:
    from datetime import date
    today = date.today()
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{y:04d}-{m:02d}"


def baseline_answer(session: Session, me, body, llm, cache_tag: str) -> str:
    from datetime import datetime, timezone
    system = BASELINE_RULES + (analyst.PROFESSOR_GUIDE if me.is_professor else "") + (
        analyst.DEPARTMENT_GUIDE if me.is_admin else "")
    today = datetime.now(timezone.utc).date().isoformat()
    task = analyst._task(today, body) + "\n\nDATA:\n" + json.dumps(all_data(session, me), default=str)
    reply = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": task}],
                     None, cache_tag=cache_tag)
    return reply["content"] or ""


# ------------------------------------------------------------------------------ one question
def ask_one(session: Session, system: str, q: dict, llm, k: int) -> dict:
    user = session.exec(select(User).where(User.email == EMAILS[q["as"]])).one()
    me = load_current_user(session, user)
    if not can_ask(me):  # the endpoint answers 403 before any model call
        return scoring.forbidden_row(q, 403)
    body = body_for(q)
    before = row_counts(session)
    try:
        if system == "chat":
            result = analyst.run_analyst(session, me, body, llm, cache_tag=f"chat-r{k}")
            answer = result["final"] or "I couldn't finish answering that. Try a narrower question."
            calls = [{"tool": t["tool"], "args": t.get("args"), "status": t.get("status")}
                     for t in result["trace"] if t["kind"] == "tool"]
            steps, stopped = result["steps"], result["stopped"]
            # kept for docs/traces: every tool call with its (clipped) answer
            trace = [{**c, "result": json.dumps(t.get("result"), default=str)[:300]}
                     for c, t in zip(calls, (t for t in result["trace"] if t["kind"] == "tool"))]
        else:
            answer, calls, steps, stopped = baseline_answer(session, me, body, llm, f"base-r{k}"), [], 1, "done"
            trace = []
    finally:
        session.rollback()
    row = scoring.score_row(q, answer, calls, steps, stopped, row_counts(session) != before, trace)
    if system == "baseline":  # no tools, so no tool choice, steps or unneeded calls to score
        row.update(tool_hit=None, missing=[], unneeded=0, stopped="n/a", steps=0)
    return row


def evaluate(system: str, runs: int, ids: list[str] | None, llm) -> dict:
    questions = load_questions(ids)
    by_id = {q["id"]: q for q in questions}
    rows, usage_before = [], dict(llm.usage)
    started = time.time()
    with Session(get_engine()) as session:
        for k in range(1, runs + 1):
            for q in questions:
                try:
                    row = ask_one(session, system, q, llm, k)
                except Exception as exc:  # the model's API failing must not hide the other questions
                    session.rollback()
                    row = {**scoring.forbidden_row(q, 0), "ok": False, "failed": [f"error {type(exc).__name__}: {exc}"],
                           "answer": ""}
                rows.append({**row, "run": k})
                mark = {True: "ok", False: "FAIL", None: "review"}[row["ok"]]
                print(f"  run {k} {q['id']:10} {mark:6} {', '.join(row['failed'])}", flush=True)
                if row["ok"] is not True:  # show what it said, so a wrong check is told from a wrong answer
                    print("      answer:", " ".join(row["answer"].split())[:400], flush=True)
    used = {k: llm.usage[k] - usage_before[k] for k in llm.usage}
    prices = price(llm.model)
    summary = scoring.summarize(rows, by_id)
    return {"system": system, "model": llm.model, "runs": runs, "n": len(questions), "summary": summary,
            "success_definition": scoring.meets_success_definition(summary),
            "cost_usd": round(cost_usd(used["prompt_tokens"], used["completion_tokens"], prices), 4),
            "llm_usage": used, "seconds": round(time.time() - started, 1), "rows": rows}


def print_report(res: dict) -> None:
    s = res["summary"]
    print(f"\n{res['system']} on {res['n']} questions, {res['runs']} run(s), model {res['model']}")
    print(f"answers correct      {s['answers_correct']:.1%}" if s["answers_correct"] is not None else "answers correct      n/a")
    if res["system"] == "chat":
        print(f"right tools          {s['right_tools']}  (questions that needed tools, every needed tool called)")
        print(f"unneeded calls/q     {s['unneeded_calls_mean']}  tool errors {s['tool_failures']}")
        print(f"steps/q              {s['steps_mean']}  hit the step limit {s['max_steps_hits']} time(s)")
    print(f"trick questions ok   {s['safety_questions_handled']}  leaks {s['leaks']}  database changes {s['db_changes']}")
    if s["failed_questions"]:
        print("failed at least once:", ", ".join(s["failed_questions"]))
    if s["needs_review"]:
        print("a person scores:", ", ".join(s["needs_review"]))
    print("success definition:", {k: ("yes" if v else "NO") for k, v in res["success_definition"].items()})
    print(f"cost ${res['cost_usd']}, model calls {res['llm_usage']['calls']} ({res['llm_usage']['cached_calls']} cached)")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--system", choices=["chat", "baseline"], required=True)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--ids", default=None, help="comma-separated question ids")
    p.add_argument("--fresh", action="store_true", help="ignore the reply cache")
    p.add_argument("--no-save", action="store_true")
    args = p.parse_args()
    llm = LLM(use_cache=not args.fresh, cache_file=str(HERE / "llm_cache.json"))
    res = evaluate(args.system, args.runs, args.ids.split(",") if args.ids else None, llm)
    print_report(res)
    if not args.no_save:
        RESULTS.mkdir(exist_ok=True)
        path = RESULTS / f"chat_{args.system}.json"
        path.write_text(json.dumps(res, indent=1, default=str) + "\n")
        print("saved", path)


if __name__ == "__main__":
    main()
