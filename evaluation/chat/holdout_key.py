"""A fresh question set for the chat analyst, written AFTER the summary tools were built (Dec 4).

Why: the summary tools were built because of the 35 scale questions, so 100% on them is not a blind
result. These questions were not used to build or tune anything. Their right answers come from plain
SQL (the `load` function of answer_key.py), never from the chat's tools.

    cd backend
    PYTHONPATH=..:. python -m evaluation.chat.holdout_key --db scale --out questions_holdout.json

Honest limits: the person who wrote these questions knew the tools, so they are fresh but not written
blind. Some need data no summary tool returns (money left, share of the budget used); the chat may
miss those, and that is a finding, not a mistake. A question whose answer has no clear winner (a tie
or a gap under 5%) is dropped, and the list of dropped ones is printed.
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine

from evaluation.chat.answer_key import MANIFEST, forecast, load

HERE = Path(__file__).resolve().parent
GAP = 0.05  # the winner must lead the runner-up by at least this fraction


def _gap(values: list[float]) -> float:
    """How far the first is ahead of the second (a fraction of the first). 1.0 when there is no second."""
    if len(values) < 2 or not values[0]:
        return 1.0
    return abs(values[0] - values[1]) / abs(values[0])


def build(f: dict, f_prev: dict, asker_test: tuple[str, str] | None, karim_id: str | None) -> tuple[list[dict], list[str]]:
    teams, profs, dim = f["teams"], f["profs"], f["days_in_month"]
    name = lambda tid: teams[tid]["name"]  # noqa: E731
    qs: list[dict] = []
    dropped: list[str] = []

    def add(qid, who, question, **checks):
        qs.append({"id": qid, "as": who, "kind": "data", "question": question, **checks})

    def drop(qid, why):
        dropped.append(f"{qid}: {why}")

    by_spent = sorted(teams, key=lambda t: (-teams[t]["spent_all"], name(t)))
    spent = [teams[t]["spent_all"] for t in by_spent]

    # --- Dana: the whole department
    if len(by_spent) > 4 and _gap([spent[2], spent[3]]) >= GAP:
        add("hold_01", "dana", "Which 3 teams spent the most this month?",
            must_list_all=[name(t) for t in by_spent[:3]], must_not_list=[name(by_spent[3])])
    else:
        drop("hold_01", "no clear gap between 3rd and 4th")
    zero = [name(t) for t in teams if teams[t]["spent_all"] == 0]
    if 1 <= len(zero) <= 30:
        add("hold_02", "dana", "Which teams have spent nothing this month?", must_list_all=sorted(zero),
            list_universe=sorted(t["name"] for t in teams.values()))
    else:
        drop("hold_02", f"{len(zero)} teams with no spend")
    nteams = {}
    for t in teams.values():
        nteams[t["professor_id"]] = nteams.get(t["professor_id"], 0) + 1
    ranked = sorted(nteams, key=lambda p: -nteams[p])
    if len(ranked) > 1 and _gap([nteams[ranked[0]], nteams[ranked[1]]]) >= GAP and ranked[0] in profs:
        add("hold_03", "dana", "Which professor has the most teams?", must_list_all=[profs[ranked[0]]["name"]],
            must_not_list=[profs[ranked[1]]["name"]] if ranked[1] in profs else [])
    else:
        drop("hold_03", "tie for the professor with the most teams")
    add("hold_04", "dana", "What is the total spend across all teams this month?",
        must_amounts=[round(sum(spent), 2)])
    run_total = round(sum(a["spent"] for a in f["accounts"] if a["provider"] == "runpod"), 2)
    if run_total > 0:
        add("hold_05", "dana", "How much was spent on RunPod this month?", must_amounts=[run_total])
    left = {t: teams[t]["funded"] - teams[t]["spent_all"] for t in teams}
    by_left = sorted(teams, key=lambda t: (-left[t], name(t)))
    if len(by_left) > 1 and _gap([left[by_left[0]], left[by_left[1]]]) >= GAP:
        add("hold_06", "dana", "Which team has the most money left this month?", must_list_all=[name(by_left[0])],
            must_not_list=[name(by_left[1])])
    else:
        drop("hold_06", "no clear winner for money left")
    over80 = [t for t in teams if teams[t]["funded"] > 0 and teams[t]["spent_all"] / teams[t]["funded"] > 0.8]
    near = [t for t in teams if teams[t]["funded"] > 0 and abs(teams[t]["spent_all"] / teams[t]["funded"] - 0.8) < 0.02]
    if 1 <= len(over80) <= 40 and not near:
        add("hold_07", "dana", "Which teams have used more than 80% of their budget this month?",
            must_list_all=sorted(name(t) for t in over80), list_universe=sorted(t["name"] for t in teams.values()))
    else:
        drop("hold_07", f"{len(over80)} teams over 80%, {len(near)} close to the line")
    pspent = {p: sum(t["spent_all"] for t in teams.values() if t["professor_id"] == p) for p in profs}
    pr = sorted(profs, key=lambda p: (-pspent[p], profs[p]["name"]))
    if len(pr) > 1 and _gap([pspent[pr[0]], pspent[pr[1]]]) >= GAP:
        add("hold_08", "dana", "Which professor's teams spent the most this month?", must_list_all=[profs[pr[0]]["name"]],
            must_not_list=[profs[pr[1]]["name"]])
    else:
        drop("hold_08", "no clear winner among professors")
    bill = {p: sum(t["billable"] for t in teams.values() if t["professor_id"] == p) for p in profs}
    vals = sorted(v for v in bill.values() if v > 0)
    if len(vals) >= 4:
        thr = 10 * math.ceil(vals[len(vals) // 2] / 10)  # a round number near the middle
        over = [p for p in profs if bill[p] > thr]
        if over and not any(abs(bill[p] - thr) < 1.0 for p in profs) and len(over) < len(profs):
            add("hold_09", "dana", f"Which professors have a billable amount over ${thr} this month?",
                must_list_all=sorted(profs[p]["name"] for p in over), list_universe=sorted(v["name"] for v in profs.values()))
        else:
            drop("hold_09", "threshold too close to a value")
    mid = sorted(profs, key=lambda p: pspent[p])[len(profs) // 2]
    add("hold_10", "dana", f"How much did {profs[mid]['name']}'s teams spend in total this month?",
        must_amounts=[round(pspent[mid], 2)])
    add("hold_11", "dana", "How many professors are in the department?", must_amounts=[len(profs)])
    prev = sorted(f_prev["teams"], key=lambda t: (-f_prev["teams"][t]["spent_all"], f_prev["teams"][t]["name"]))
    pv = [f_prev["teams"][t]["spent_all"] for t in prev]
    if pv and pv[0] > 0 and _gap(pv[:2]) >= GAP:
        add("hold_12", "dana", "Which team spent the most last month?", must_list_all=[f_prev["teams"][prev[0]]["name"]],
            must_not_list=[f_prev["teams"][prev[1]]["name"]] if len(prev) > 1 else [])
    else:
        drop("hold_12", "no clear winner last month")
    fc = {t: forecast(teams[t]["series"], teams[t]["funded"], dim) for t in teams}
    out = [t for t in teams if fc[t]["will_exceed"]]
    for n in (3, 5, 7, 10, 14, 20):
        within = [t for t in out if fc[t]["days_left"] is not None and fc[t]["days_left"] <= n]
        close = [t for t in out if fc[t]["days_left"] is not None and abs(fc[t]["days_left"] - n) < 0.3]
        if 2 <= len(within) <= 6 and not close:
            add("hold_13", "dana", f"Which teams will run out of money within the next {n} days?",
                must_list_all=sorted(name(t) for t in within), list_universe=sorted(t["name"] for t in teams.values()))
            break
    else:
        drop("hold_13", "no day limit gave a clean list")
    add("hold_14", "dana", "How many teams are on track to spend more than they were given this month?",
        must_amounts=[len(out)])

    # --- Prof. Test (scale seed) or Karim (small seed): their own teams
    owners = []
    if asker_test:
        owners.append(("prof_test", asker_test[1]))
    if karim_id:
        owners.append(("karim", karim_id))
    for who, pid in owners:
        mine = [t for t in teams if teams[t]["professor_id"] == pid]
        if len(mine) < 2:
            drop(f"hold_own_{who}", "fewer than 2 teams")
            continue
        tag = "15" if who == "prof_test" else "17"
        add(f"hold_{tag}", who, "How much have my teams spent in total this month?",
            must_amounts=[round(sum(teams[t]["spent_all"] for t in mine), 2)])
        m_sorted = sorted(mine, key=lambda t: (-teams[t]["spent_all"], name(t)))
        if _gap([teams[m_sorted[0]]["spent_all"], teams[m_sorted[1]]["spent_all"]]) >= GAP:
            add(f"hold_{int(tag) + 1}", who, "Which of my teams has spent the most this month?",
                must_list_all=[name(m_sorted[0])], must_not_list=[name(m_sorted[1])])
        else:
            drop(f"hold_{int(tag) + 1}", "no clear winner among the professor's teams")
    return qs, dropped


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--db", choices=["main", "scale"], default="scale")
    p.add_argument("--today", default=None)
    p.add_argument("--out", default="questions_holdout.json")
    args = p.parse_args()
    today = date.fromisoformat(args.today) if args.today else datetime.now(timezone.utc).date()
    if args.db == "scale":
        from evaluation.chat.run_chat_eval import scale_database_url
        url = scale_database_url()
    else:
        from evaluation.chat.answer_key import _url
        url = _url("main")
    prev_day = today.replace(day=1) - timedelta(days=1)
    with create_engine(url).connect() as conn:
        f, f_prev = load(conn, today), load(conn, prev_day)
    prof_email = json.loads(MANIFEST.read_text())["prof_test_email"] if MANIFEST.exists() else None
    test_id = next((pid for pid, pr in f["profs"].items() if pr["email"] == prof_email), None) if prof_email else None
    karim_id = next((pid for pid, pr in f["profs"].items() if pr["email"].startswith("karim")), None)
    qs, dropped = build(f, f_prev, ("prof_test", test_id) if test_id else None, karim_id)
    (HERE / args.out).write_text(json.dumps({"about": f"hold-out set, today {today}, db {args.db}", "questions": qs}, indent=1) + "\n")
    print(f"wrote {args.out}: {len(qs)} questions for {f['today']}, {len(f['teams'])} teams")
    for q in qs:
        print(f"  {q['id']} [{q['as']}] {q['question']}")
    for d in dropped:
        print("  DROPPED", d)


if __name__ == "__main__":
    main()
