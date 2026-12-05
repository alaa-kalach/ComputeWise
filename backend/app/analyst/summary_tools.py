"""Summary tools of the analyst: one call answers a question about ALL the teams (or professors)
the asker may see.

Why they exist: the per-team tools need one call per team, so a question about 100 teams runs
out of the analyst's 8 steps (scale test, Dec 4: 7 of the 11 department-wide questions). Each
summary tool calls the SAME functions as the per-team tools (forecast_spend,
detect_spend_anomalies, get_professor_budget), so the rules and the numbers are the same; the
looping, filtering and sorting happen here in code instead of in the model.

Scope: AnalystServer passes only the team ids (or professor ids) the asker may see, exactly as for
the per-team tools. Nothing outside that set is read, so a professor's summary covers his own teams
and the department's covers its own department.

Read-only. Results are kept short, with the totals first, because the loop cuts a tool result at a
fixed length and a cut result must still hold what the question needs.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

from sqlmodel import Session, select

from app.agent.tools.anomalies import tool_detect_spend_anomalies
from app.agent.tools.department import tool_get_professor_budget
from app.agent.tools.forecast import tool_forecast_spend
from app.budget.ledger import period_of
from app.models import Group, LedgerEntry, LedgerType, Professor, User


def _money(d: Decimal | float) -> float:
    return round(float(d), 2)


def _period(period: str | None) -> str | None:
    """'YYYY-MM', this month when left out, None when it does not look like a month."""
    period = period or period_of(datetime.now(timezone.utc))
    return period if len(period) == 7 and period[4] == "-" else None


def _teams(session: Session, allowed: set[uuid.UUID]) -> list[Group]:
    if not allowed:
        return []
    return list(session.exec(select(Group).where(Group.id.in_(allowed)).order_by(Group.name)).all())  # type: ignore[attr-defined]


def _professor_names(session: Session, teams: list[Group]) -> dict[uuid.UUID, str | None]:
    prof_ids = {g.professor_id for g in teams}
    if not prof_ids:
        return {}
    user_of = {p.id: p.user_id for p in session.exec(
        select(Professor).where(Professor.id.in_(prof_ids))).all()}  # type: ignore[attr-defined]
    names = {u.id: u.name for u in session.exec(
        select(User).where(User.id.in_(set(user_of.values())))).all()}  # type: ignore[attr-defined]
    return {pid: names.get(uid) for pid, uid in user_of.items()}


def tool_teams_at_risk(session: Session, allowed: set[uuid.UUID]) -> dict:
    """Every team the asker sees, checked with forecast_spend (the recent daily rate continues to
    the end of the month). at_risk_count says how many will run out this month; `teams` lists them,
    soonest first. `closest_to_running_out` is always filled when any team has money, at risk or
    not, so "none will run out; the closest is X" can be answered from one call."""
    teams = _teams(session, allowed)
    profs = _professor_names(session, teams)
    at_risk, checked = [], []
    for g in teams:
        if g.archived_at is not None:
            continue
        f = tool_forecast_spend(session, str(g.id))
        if f.get("status") != "ok":
            continue  # a team with no money and no spend: nothing to run out of
        row = {
            "team": g.name, "professor": profs.get(g.professor_id),
            "funded_usd": f["balance_usd"], "spent_usd": f["spent_usd"], "remaining_usd": f["remaining_usd"],
            "projected_total_usd": f["projected_total_usd"], "days_until_runout": f["days_until_runout"],
            "days_left_in_month": f["days_left"], "will_run_out_this_month": bool(f["will_exceed"]),
        }
        checked.append(row)
        if f["will_exceed"]:
            at_risk.append(row)
    at_risk.sort(key=lambda r: (r["days_until_runout"] is None, r["days_until_runout"] or 0.0, r["team"]))

    def share_left(r: dict) -> float:
        return r["remaining_usd"] / r["funded_usd"] if r["funded_usd"] else 0.0

    closest = at_risk[0] if at_risk else (min(checked, key=lambda r: (share_left(r), r["team"])) if checked else None)
    return {"status": "ok", "teams_checked": len(checked), "at_risk_count": len(at_risk),
            "closest_to_running_out": closest,
            "closest_is": ("the team that runs out first" if at_risk else
                           "the team with the smallest share of its money left (no team runs out this month)"),
            "teams": at_risk}


def tool_spend_by_team(session: Session, allowed: set[uuid.UUID], period: str | None = None) -> dict:
    """Every team's spend for one month, biggest first, with the total."""
    period = _period(period)
    if period is None:
        return {"status": "failed", "detail": "period must look like 2026-12"}
    teams = _teams(session, allowed)
    spent: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    if teams:
        for gid, amount in session.exec(select(LedgerEntry.group_id, LedgerEntry.amount).where(
                LedgerEntry.period == period, LedgerEntry.type == LedgerType.spend,
                LedgerEntry.group_id.in_({g.id for g in teams}))).all():  # type: ignore[attr-defined]
            spent[gid] += -amount
    # A deleted team still counts (its spend happened) but says so: listed as a live team, it read
    # as one of the professor's current teams (Dec 5, "FYP Team 3: $0.00").
    rows = sorted(({"team": g.name + (" (deleted)" if g.archived_at is not None else ""),
                    "spent_usd": _money(spent.get(g.id, Decimal(0)))} for g in teams),
                  key=lambda r: (-r["spent_usd"], r["team"]))
    # The teams with no spend come first, as their own list: they sit at the end of a long list, and on
    # 106 teams the chat went looking team by team and ran out of steps (dev set, Dec 5).
    none = [r["team"] for r in rows if r["spent_usd"] == 0 and not r["team"].endswith("(deleted)")]
    return {"status": "ok", "period": period, "teams": len(rows), "no_spend_count": len(none), "no_spend": none,
            "total_spent_usd": _money(sum(spent.values(), Decimal(0))), "spent_by_team": rows}


def tool_spend_jumps(session: Session, allowed: set[uuid.UUID]) -> dict:
    """The teams with a key or pod whose spend jumped, biggest jump first. Same rule as
    detect_spend_anomalies (this month's daily spend only)."""
    teams = _teams(session, allowed)
    profs = _professor_names(session, teams)
    rows = []
    for g in teams:
        found = tool_detect_spend_anomalies(session, str(g.id))
        anomalies = found.get("anomalies") or [] if found.get("status") == "ok" else []
        if not anomalies:
            continue
        rows.append({
            "team": g.name, "professor": profs.get(g.professor_id),
            "biggest_jump_usd": round(max(a["latest_usd"] - a["baseline_usd"] for a in anomalies), 2),
            "jumps": [{"kind": a["kind"], "latest_usd": a["latest_usd"], "baseline_usd": a["baseline_usd"],
                       "ratio": a.get("ratio")} for a in anomalies],
        })
    rows.sort(key=lambda r: (-r["biggest_jump_usd"], r["team"]))
    return {"status": "ok", "teams_checked": len(teams), "teams_with_a_jump": len(rows),
            "note": "A jump is a key or pod whose latest day of spend is at least 3 times its recent daily "
                    "average and at least $1 more, or whose spend rose every day for 5 days. Only this month's "
                    "spend is compared. A team that is not listed had no jump.",
            "teams": rows}


NEAR_CEILING = 0.8  # "close to his ceiling": 80% spent, or on course to pass it this month


def tool_professor_budgets(session: Session, allowed: set[uuid.UUID]) -> dict:
    """Every professor of the department in one list, with the department totals first.

    budget_ceiling_usd is his monthly budget from the department (None = tracking only: no
    ceiling, so he can't be near one). near_ceiling = 80% of it spent, or projected to pass it by
    the end of the month. `near_ceiling` at the top names those professors, so "none" is an answer."""
    rows = []
    for pid in allowed:
        p = tool_get_professor_budget(session, str(pid))
        if p.get("status") != "ok":
            continue  # a removed professor
        ceiling = p["grant_ceiling_usd"]  # the shared tool's name for his BUDGET ceiling
        pct = p["pct_of_ceiling_spent"]
        near = ceiling is not None and ((pct or 0.0) >= NEAR_CEILING or bool(p["will_exceed_ceiling"]))
        rows.append({
            "professor": p["name"], "budget_ceiling_usd": ceiling, "tracking_only": ceiling is None,
            "spent_usd": p["spent_usd"], "share_of_ceiling_spent": pct,
            "projected_month_total_usd": p["projected_demand_usd"],
            "projected_to_pass_ceiling": bool(p["will_exceed_ceiling"]), "near_ceiling": near,
            "billable_usd": p["billable_spent_usd"], "observed_usd": p["observed_spent_usd"],
            "teams": len(p["team_ids"]),
        })
    rows.sort(key=lambda r: (r["share_of_ceiling_spent"] is None, -(r["share_of_ceiling_spent"] or 0.0),
                             r["professor"] or ""))
    near = [r["professor"] for r in rows if r["near_ceiling"]]
    # What to bill each professor, as its own list: the chat once gave the department's total as one
    # professor's bill (dev set, Dec 5). Billable = spent through a department account.
    bill = sorted(({"professor": r["professor"], "bill_usd": r["billable_usd"]} for r in rows if r["billable_usd"] > 0),
                  key=lambda b: b["professor"] or "")
    return {"status": "ok", "professors": len(rows), "bill_each_professor": bill,
            "near_ceiling_count": len(near), "near_ceiling": near,
            "with_a_ceiling": sum(1 for r in rows if not r["tracking_only"]),
            "tracking_only": sum(1 for r in rows if r["tracking_only"]),
            "total_spent_usd": _money(sum(r["spent_usd"] for r in rows)),
            "total_billable_usd": _money(sum(r["billable_usd"] for r in rows)),
            "total_observed_usd": _money(sum(r["observed_usd"] for r in rows)),
            "professor_list": rows}
