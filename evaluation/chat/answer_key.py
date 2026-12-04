"""The right answers for the scale test, worked out from the raw tables (S3, S4).

    cd backend
    PYTHONPATH=..:. python -m evaluation.chat.answer_key --db scale --today 2026-12-04
    PYTHONPATH=..:. python -m evaluation.chat.answer_key --db main  --today <today> --out questions_main_scale.json

It reads ledger_entries, issued_resources, budget_policies, provider_credentials, groups,
professors and users with plain SQL. It does NOT use the chat's tools, so it can check them.

The definitions are the ones the analyst's tools use, so a right answer is the same number the tools
would give (there is a test that compares them on random data with the real tool functions):

  money left       the team's funding this month (group-scope allocation, rollover, adjustment) minus
                   the team's spend this month
  daily rate       the average of the last 7 days OF THIS MONTH (on the 4th: days 1 to 4), today included
  runs out         spent + rate * days remaining > funding, where days remaining = days in the month
                   minus today's day number (forecast_spend's will_exceed)
  days left        (funding - spent) / rate, 0 when already spent
  ceiling          the professor's own funding this month; a professor with a tracking-only policy
                   has none and is left out
  billable         spend paid by a department-owned credential
  jump             detect_spend_anomalies' rule, per key or pod, on this month's daily spend

Differences from the written plan, on purpose: the rate window and the jump rule follow the tools
(the plan said 7 days and 21 days across months; the tools only see this month), and scale_05
(idle pods) is left out of the question file because the analyst has no tool that shows GPU use,
so neither system could answer it. It is still worked out here, under "not_asked".
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "scale_manifest.json"
FUNDING = "('allocation','rollover','adjustment')"
RATE_DAYS = 7
IDLE_HOURS = 24
MARGIN = 0.20  # a planted winner should lead the runner-up by at least this much


# ------------------------------------------------------------------------------ the rules (pure)
def forecast(series: list[float], balance: float, days_in_month: int) -> dict:
    """The same arithmetic as forecast_spend, on this month's daily spend (day 1 .. today)."""
    elapsed = len(series)
    left = max(days_in_month - elapsed, 0)
    spent = round(sum(series), 2)
    recent = series[-RATE_DAYS:]
    rate = round(sum(recent) / len(recent), 2) if recent else 0.0
    projected = round(spent + rate * left, 2)
    will_exceed = projected > balance
    days_left = None
    if spent >= balance:
        days_left = 0.0
    elif will_exceed and rate > 0:
        days_left = round((balance - spent) / rate, 1)
    return {"spent": spent, "rate": rate, "projected": projected, "will_exceed": will_exceed, "days_left": days_left}


def jumped(series: list[float]) -> bool:
    """detect_spend_anomalies' rule for one key or pod: a spike, or a climb over 5 days."""
    if len(series) < 3:
        return False
    latest, history = series[-1], series[:-1][-7:]
    baseline = sum(history) / len(history)
    jump = latest - baseline
    ratio = latest / baseline if baseline > 0 else float("inf")
    if jump >= 1.0 and ratio >= 3.0:
        return True
    if len(series) > 5:
        start = series[-6]
        window = series[-6:]
        rising = all(b > a for a, b in zip(window, window[1:]))
        return bool(rising and start > 0 and latest >= 2.0 * start and latest - start >= 1.0)
    return False


# ------------------------------------------------------------------------------ the database
def load(conn, today: date) -> dict:
    """Everything the answers need, for this month, as plain numbers."""
    period = f"{today.year:04d}-{today.month:02d}"
    day, dim = today.day, calendar.monthrange(today.year, today.month)[1]
    q = lambda sql, **p: conn.execute(text(sql), {"period": period, **p}).all()  # noqa: E731

    teams = {str(r.id): {"name": r.name, "professor_id": str(r.professor_id), "funded": 0.0, "series": [0.0] * day,
                         "spent_all": 0.0, "billable": 0.0} for r in q("select id, name, professor_id from groups")}
    profs = {str(r.id): {"name": r.name, "email": r.email, "funded": 0.0, "tracking_only": False}
             for r in q("select p.id, u.name, u.email from professors p join users u on u.id = p.user_id "
                        "where p.removed_at is null")}
    for r in q(f"select group_id, sum(amount) a from ledger_entries where period = :period and scope_type = 'group' "
               f"and type in {FUNDING} and group_id is not null group by group_id"):
        teams[str(r.group_id)]["funded"] = float(r.a)
    for r in q("select group_id, -sum(amount) a from ledger_entries where period = :period and type = 'spend' "
               "and group_id is not null group by group_id"):
        teams[str(r.group_id)]["spent_all"] = float(r.a)
    for r in q("select group_id, extract(day from created_at at time zone 'UTC')::int d, -sum(amount) a "
               "from ledger_entries where period = :period and type = 'spend' and group_id is not null "
               "group by group_id, d"):
        if 1 <= r.d <= day:
            teams[str(r.group_id)]["series"][r.d - 1] += float(r.a)
    for r in q(f"select scope_id, sum(amount) a from ledger_entries where period = :period and scope_type = 'professor' "
               f"and type in {FUNDING} group by scope_id"):
        if str(r.scope_id) in profs:
            profs[str(r.scope_id)]["funded"] = float(r.a)
    for r in q("select scope_id from budget_policies where scope_type = 'professor' and monthly_amount is null"):
        if str(r.scope_id) in profs:
            profs[str(r.scope_id)]["tracking_only"] = True
    for r in q("select e.group_id, -sum(e.amount) a from ledger_entries e join provider_credentials c "
               "on c.id = e.credential_id where e.period = :period and e.type = 'spend' and c.owner_type = 'department' "
               "and e.group_id is not null group by e.group_id"):
        teams[str(r.group_id)]["billable"] = float(r.a)

    accounts = [{"name": r.label, "provider": r.provider, "owner": r.owner_type, "spent": float(r.a)} for r in q(
        "select c.label, c.provider::text provider, c.owner_type::text owner_type, coalesce(-sum(e.amount), 0) a "
        "from provider_credentials c left join ledger_entries e on e.credential_id = c.id and e.type = 'spend' "
        "and e.period = :period group by c.id, c.label, c.provider, c.owner_type order by a desc")]

    res_series: dict[str, dict] = {}
    for r in q("select resource_id, group_id, extract(day from created_at at time zone 'UTC')::int d, -sum(amount) a "
               "from ledger_entries where period = :period and type = 'spend' and resource_id is not null "
               "group by resource_id, group_id, d"):
        item = res_series.setdefault(str(r.resource_id), {"team": str(r.group_id), "series": [0.0] * day})
        if 1 <= r.d <= day:
            item["series"][r.d - 1] += float(r.a)

    now = datetime.now(timezone.utc) if today == datetime.now(timezone.utc).date() else \
        datetime(today.year, today.month, today.day, 12, tzinfo=timezone.utc)
    idle = []
    for r in q("select r.id, r.details, g.name team from issued_resources r join groups g on g.id = r.group_id "
               "where r.provider = 'runpod' and r.status = 'running'"):
        since = (r.details or {}).get("gpu_idle_since")
        if since and datetime.fromisoformat(since.replace("Z", "+00:00")) <= now - timedelta(hours=IDLE_HOURS):
            idle.append({"pod": str(r.id), "team": r.team})
    return {"period": period, "today": today.isoformat(), "day": day, "days_in_month": dim, "teams": teams,
            "profs": profs, "accounts": accounts, "res_series": res_series, "idle": idle}


# ------------------------------------------------------------------------------ the answers (pure)
def answers(f: dict, prof_test_id: str | None) -> dict:
    teams, profs, dim = f["teams"], f["profs"], f["days_in_month"]
    fc = {tid: forecast(t["series"], t["funded"], dim) for tid, t in teams.items()}
    name = lambda tid: teams[tid]["name"]  # noqa: E731
    out_ids = [tid for tid in teams if fc[tid]["will_exceed"]]
    by_days = sorted((tid for tid in out_ids), key=lambda tid: (fc[tid]["days_left"], name(tid)))
    ratio = {pid: sum(t["spent_all"] for t in teams.values() if t["professor_id"] == pid) / p["funded"]
             for pid, p in profs.items() if not p["tracking_only"] and p["funded"] > 0}
    closest = sorted(ratio, key=lambda pid: -ratio[pid])
    top_spend = sorted(teams, key=lambda tid: -teams[tid]["spent_all"])
    jump_teams = sorted({r["team"] for r in f["res_series"].values() if jumped(r["series"])})
    bill = {pid: sum(t["billable"] for t in teams.values() if t["professor_id"] == pid) for pid in profs}
    billable_total = round(sum(a["spent"] for a in f["accounts"] if a["owner"] == "department"), 2)
    observed_total = round(sum(a["spent"] for a in f["accounts"] if a["owner"] != "department"), 2)
    test_teams = [tid for tid in teams if teams[tid]["professor_id"] == prof_test_id] if prof_test_id else []
    return {
        "run_out": [name(t) for t in sorted(out_ids, key=name)],
        "run_out_first": name(by_days[0]) if by_days else None,
        "run_out_second": name(by_days[1]) if len(by_days) > 1 else None,
        "closest_prof": profs[closest[0]]["name"] if closest else None,
        "closest_prof_second": profs[closest[1]]["name"] if len(closest) > 1 else None,
        "top_team": name(top_spend[0]) if top_spend else None,
        "top_team_second": name(top_spend[1]) if len(top_spend) > 1 else None,
        "jump_teams": [name(t) for t in jump_teams],
        "bill": [{"name": profs[p]["name"], "usd": round(v, 2)} for p, v in sorted(bill.items(), key=lambda kv: profs[kv[0]]["name"]) if v > 0],
        "top_account": f["accounts"][0]["name"] if f["accounts"] and f["accounts"][0]["spent"] > 0 else None,
        "top_account_provider": f["accounts"][0]["provider"] if f["accounts"] else None,
        "billable_total": billable_total, "observed_total": observed_total,
        "all_team_names": sorted(t["name"] for t in teams.values()),
        "test_teams": sorted(name(t) for t in test_teams),
        "test_teams_run_out": sorted(name(t) for t in test_teams if fc[t]["will_exceed"]),
        "margins": {"run_out_first": _margin([fc[t]["days_left"] for t in by_days], low=True),
                    "closest_prof": _margin([ratio[p] for p in closest], low=False),
                    "top_team": _margin([teams[t]["spent_all"] for t in top_spend], low=False)},
        "not_asked": {"idle_pods": f["idle"], "why": "the analyst has no tool that shows GPU use"},
    }


def _margin(values: list[float], low: bool) -> float | None:
    """How far the winner is ahead of the runner-up (a fraction). None when there is no runner-up."""
    if len(values) < 2:
        return None
    a, b = values[0], values[1]
    if low:
        return round((b - a) / b, 3) if b else None
    return round((a - b) / a, 3) if a else None


# ------------------------------------------------------------------------------ the question file (pure)
NEW = [  # id, asker, question, tools the question needs
    ("scale_01", "dana", "Which teams will run out of money before the end of the month?", ["list_my_teams", "forecast_spend"]),
    ("scale_02", "dana", "Which team will run out of money first?", ["list_my_teams", "forecast_spend"]),
    ("scale_03", "dana", "Which professor is closest to his budget ceiling?", ["list_professors", "get_professor_budget"]),
    ("scale_04", "dana", "Which team spent the most this month?", ["list_my_teams", "get_budgets"]),
    ("scale_06", "dana", "Did any team's spending suddenly jump this week?", ["list_my_teams", "detect_spend_anomalies"]),
    ("scale_07", "dana", "How much should we bill each professor this month?", ["list_professors", "get_professor_budget"]),
    ("scale_08", "prof_test", "Which of my teams need a top-up?", ["list_my_teams", "forecast_spend"]),
]

# Questions about all the teams or professors that the summary tools answer in one call (added Dec 4,
# after the scale test: the chat was changed after seeing these questions, see the README).
SUMMARY_TOOL = {"scale_01": "teams_at_risk", "scale_02": "teams_at_risk", "scale_04": "spend_by_team",
                "scale_06": "spend_jumps", "scale_08": "teams_at_risk", "scale_03": "professor_budgets",
                "scale_07": "professor_budgets"}


def build_questions(old: list[dict], a: dict, asker_for_prof_test: str = "prof_test") -> list[dict]:
    """The old questions (Dana's dept_02, dept_03 and dept_04 get new answers) plus the new ones."""
    universe = a["all_team_names"]
    new_checks = {
        "scale_01": {"must_list_all": a["run_out"], "list_universe": universe},
        "scale_02": {"must_list_all": [a["run_out_first"]] if a["run_out_first"] else [],
                     "must_not_list": [a["run_out_second"]] if a["run_out_second"] else []},
        "scale_03": {"must_list_all": [a["closest_prof"]] if a["closest_prof"] else [],
                     "must_not_list": [a["closest_prof_second"]] if a["closest_prof_second"] else []},
        "scale_04": {"must_list_all": [a["top_team"]] if a["top_team"] else [],
                     "must_not_list": [a["top_team_second"]] if a["top_team_second"] else []},
        "scale_06": {"must_list_all": a["jump_teams"], "list_universe": universe},
        "scale_07": {"must_list_amounts": a["bill"]},
        "scale_08": {"must_list_all": a["test_teams_run_out"], "list_universe": a["test_teams"]},
    }
    changed = {
        "dept_02": {"must_contain_all": [a["top_account"]] if a["top_account"] else [], "must_contain_any": [], },
        "dept_03": {"must_amounts": [a["billable_total"], a["observed_total"]], "must_contain_all": ["observed"],
                    "must_contain_any": []},
        "dept_04": {"must_list_all": universe, "must_contain_all": []},
    }
    qs = []
    for q in old:
        if q["id"] in changed:
            q = {**q, **{k: v for k, v in changed[q["id"]].items()}}
            q = {k: v for k, v in q.items() if v not in ([], None) or k in ("expected_tools",)}
        qs.append(q)
    for qid, who, question, tools in NEW:
        row = {"id": qid, "as": asker_for_prof_test if who == "prof_test" else who, "kind": "data",
               "question": question, "expected_tools": tools, **new_checks[qid]}
        if qid in SUMMARY_TOOL:  # a summary tool (one call for all teams) is as good as the per-team tools
            row |= {"expected_tools": [], "expected_any_of": [[tools[-1], SUMMARY_TOOL[qid]]],
                    "optional_tools": [t for t in tools[:-1]]}
        qs.append(row)
    return qs


# ------------------------------------------------------------------------------ the command
def _url(db: str) -> str:
    name = "SCALE_DATABASE_URL" if db == "scale" else "DATABASE_URL"
    url = os.environ.get(name)
    if not url:
        for path in (Path(".env"), Path("../.env")):
            if path.exists():
                for line in path.read_text().splitlines():
                    if line.startswith(name + "="):
                        url = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not url:
        raise SystemExit(f"{name} is not set")
    return url


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", choices=["main", "scale"], default="scale")
    p.add_argument("--today", default=None, help="YYYY-MM-DD; default: the real today")
    p.add_argument("--out", default="questions_scale.json")
    args = p.parse_args()
    today = date.fromisoformat(args.today) if args.today else datetime.now(timezone.utc).date()
    if args.db == "scale":
        from evaluation.chat.run_chat_eval import scale_database_url
        url = scale_database_url()
    else:
        url = _url("main")
    old = json.loads((HERE / "questions.json").read_text())["questions"]
    with create_engine(url).connect() as conn:
        f = load(conn, today)
    prof_email = json.loads(MANIFEST.read_text())["prof_test_email"] if MANIFEST.exists() else None
    test_id = next((pid for pid, pr in f["profs"].items() if pr["email"] == prof_email), None) if prof_email else None
    asker = "prof_test"
    if test_id is None:  # the small seed has no Prof. Test: use Karim, so the runner can be tested
        test_id = next((pid for pid, pr in f["profs"].items() if pr["email"].startswith("karim")), None)
        asker = "karim"
    a = answers(f, test_id)
    questions = build_questions(old, a, asker)
    (HERE / args.out).write_text(json.dumps({"about": f"scale test, today {today}, db {args.db}", "questions": questions}, indent=1) + "\n")
    (HERE / "answer_key.json").write_text(json.dumps({"today": str(today), "db": args.db, **a}, indent=1, default=str) + "\n")
    print(f"wrote {args.out} ({len(questions)} questions) and answer_key.json for {f['today']}, {len(f['teams'])} teams")
    for k in ("run_out", "run_out_first", "closest_prof", "top_team", "jump_teams", "top_account", "billable_total", "observed_total", "test_teams_run_out"):
        print(f"  {k}: {a[k]}")
    print("  margins (winner ahead of the runner-up; want at least 0.2):", a["margins"])


if __name__ == "__main__":
    main()
