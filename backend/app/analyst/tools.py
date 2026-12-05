"""The analyst's tools and the guard that keeps every answer inside the asker's scope.

The model never touches the database: its only way to read anything is a tool, and every
tool call goes through AnalystServer.call, which checks it in code before it runs.

    who asks              tools                                   teams it may read
    professor             TEAM_TOOLS                              his own teams
    department admin      TEAM_TOOLS + DEPARTMENT_TOOLS           every team of his department(s)

The summary tools (teams_at_risk, spend_by_team, spend_jumps, professor_budgets) answer for ALL the
teams or professors the asker may see in one call (analyst/summary_tools.py); they get exactly the
same id sets as the per-team tools, so they cannot read anything the per-team tools could not.
    student               (no access: the endpoint answers 403)

  1. A tool outside the asker's set is refused (a professor has no department tools).
  2. Every team_id / professor_id is checked against what the asker may see; anything else
     is answered "not found", like the rest of the API (no hint that the id exists).
  3. get_ledger, get_audit_trail and get_recent_alerts only return rows of that one team and
     its keys and pods, so department-level entries (credentials, grants, other professors)
     never appear.

Read-only: there is no warn / propose / stop tool, and the endpoint rolls the session back
after the run, so even a tool that wrote something by mistake would change nothing.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import or_
from sqlmodel import Session, select

from app.agent.tools.anomalies import tool_detect_spend_anomalies
from app.agent.tools.budgets import tool_get_budgets
from app.agent.tools.department import tool_get_professor_budget
from app.agent.tools.forecast import tool_forecast_spend
from app.agent.tools.usage import tool_get_usage
from app.budget.ledger import period_of, prev_period
from app.core.auth import CurrentUser
from app.analyst.summary_tools import (
    tool_professor_budgets, tool_spend_by_team, tool_spend_jumps, tool_teams_at_risk,
)
from app.models import (
    AuditLog, Department, Escalation, Group, IssuedResource, LedgerEntry, LedgerType, Notification,
    OwnerType, Professor, ProviderCredential, User,
)

MAX_LEDGER_ROWS = 100
MAX_AUDIT_ROWS = 50
MAX_AUDIT_DAYS = 90
MAX_ALERT_ROWS = 20
MAX_TEAMS_PER_ACCOUNT = 5  # spend_by_account lists only the biggest teams of each account


# ---------------------------------------------------------------- who may read what
def allowed_group_ids(session: Session, me: CurrentUser) -> set[uuid.UUID]:
    """Teams the asker reads as staff: his own as professor, his department's as admin.
    Teams he is only a MEMBER of are not included."""
    q = select(Group.id).join(Professor, Professor.id == Group.professor_id)
    conds = []
    if me.is_admin and me.admin_department_ids:
        conds.append(Professor.department_id.in_(me.admin_department_ids))  # type: ignore[attr-defined]
    if me.is_professor and me.professor_id:
        conds.append(Group.professor_id == me.professor_id)
    if not conds:
        return set()
    return set(session.exec(q.where(or_(*conds))).all())


def allowed_professor_ids(session: Session, me: CurrentUser) -> set[uuid.UUID]:
    """Professors the asker may see the department view of: department admins only."""
    if not (me.is_admin and me.admin_department_ids):
        return set()
    return set(session.exec(
        select(Professor.id).where(Professor.department_id.in_(me.admin_department_ids))  # type: ignore[attr-defined]
    ).all())


def can_ask(me: CurrentUser) -> bool:
    return me.is_admin or me.is_professor


# ---------------------------------------------------------------- new read tools
def _names(session: Session, ids) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.name for u in session.exec(select(User).where(User.id.in_(ids))).all()}  # type: ignore[attr-defined]


def _money(d: Decimal) -> float:
    return round(float(d), 2)


def tool_list_my_teams(session: Session, allowed: set[uuid.UUID]) -> dict:
    groups = session.exec(select(Group).where(Group.id.in_(allowed)).order_by(Group.name)).all() if allowed else []  # type: ignore[attr-defined]
    profs = {p.id: p.user_id for p in session.exec(select(Professor)).all()} if groups else {}
    names = _names(session, profs.values())
    return {"status": "ok", "teams": [
        {"id": str(g.id), "name": g.name, "professor": names.get(profs.get(g.professor_id)),
         **({"deleted": True} if g.archived_at is not None else {})} for g in groups
    ]}


def tool_list_professors(session: Session, allowed: set[uuid.UUID]) -> dict:
    """The department's current professors, with how many teams each has. The count is computed
    here: a model counting a long list miscounted (hold-out, Dec 4: 66 for 34)."""
    profs = session.exec(select(Professor).where(
        Professor.id.in_(allowed), Professor.removed_at.is_(None))).all() if allowed else []  # type: ignore[attr-defined,union-attr]
    names = _names(session, [p.user_id for p in profs])
    teams: dict[uuid.UUID, int] = defaultdict(int)
    if profs:
        for pid in session.exec(select(Group.professor_id).where(
                Group.professor_id.in_([p.id for p in profs]), Group.archived_at.is_(None))).all():  # type: ignore[attr-defined,union-attr]
            teams[pid] += 1
    rows = sorted(({"id": str(p.id), "name": names.get(p.user_id), "teams": teams[p.id]} for p in profs),
                  key=lambda p: (-p["teams"], p["name"] or ""))
    return {"status": "ok", "professor_count": len(rows),
            "team_count": sum(r["teams"] for r in rows), "professors": rows}


def tool_get_ledger(session: Session, team_id: uuid.UUID, period: str | None = None) -> dict:
    """One team's money for one month: every allocation, rollover and adjustment (top-ups and
    corrections, with their notes), and the spend totalled per key or pod."""
    period = period or period_of(datetime.now(timezone.utc))
    if len(period) != 7 or period[4] != "-":
        return {"status": "failed", "detail": "period must look like 2026-12"}
    entries = session.exec(
        select(LedgerEntry).where(LedgerEntry.group_id == team_id, LedgerEntry.period == period)
        .order_by(LedgerEntry.created_at)  # type: ignore[arg-type]
    ).all()
    names = _names(session, [e.created_by for e in entries] + [e.scope_id for e in entries])
    # Split by kind: with one "movements" list the chat called the monthly budget and the rollover
    # "top-ups" (dev set, Dec 5, 3 of 3). Only an adjustment is a top-up or correction made by a person.
    groups: dict[str, list] = {"top_ups_and_corrections": [], "monthly_budget": [], "rolled_over": []}
    kind_of = {LedgerType.adjustment: "top_ups_and_corrections", LedgerType.allocation: "monthly_budget",
               LedgerType.rollover: "rolled_over"}
    spend: dict = defaultdict(Decimal)
    for e in entries:
        if e.type == LedgerType.spend:
            spend[e.resource_id] += -e.amount
            continue
        groups[kind_of[e.type]].append({
            "date": e.created_at.date().isoformat(), "type": e.type.value, "amount_usd": _money(e.amount),
            "for": "the team" if e.scope_id == team_id else names.get(e.scope_id, "a member"),
            "note": e.note, "by": names.get(e.created_by, "system") if e.created_by else "system",
        })
    resources = {r.id: r for r in session.exec(
        select(IssuedResource).where(IssuedResource.id.in_([k for k in spend if k]))).all()} if spend else {}  # type: ignore[attr-defined]
    owners = _names(session, [r.user_id for r in resources.values()])
    by_resource = sorted((
        {"resource_id": str(rid) if rid else None,
         "kind": resources[rid].provider.value if rid in resources else None,
         "owner": owners.get(resources[rid].user_id) if rid in resources else None,
         "spent_usd": _money(total)}
        for rid, total in spend.items()), key=lambda r: -r["spent_usd"])
    return {"status": "ok", "team_id": str(team_id), "period": period,
            "top_ups_and_corrections_count": len(groups["top_ups_and_corrections"]),
            **{k: v[-MAX_LEDGER_ROWS:] for k, v in groups.items()}, "spend_by_resource": by_resource,
            "total_spent_usd": _money(sum(spend.values(), Decimal(0)))}


def tool_get_audit_trail(session: Session, team_id: uuid.UUID, days: int = 30) -> dict:
    """What happened to one team and its keys and pods: who stopped, capped, approved or
    topped up what, and when. Newest first."""
    days = max(1, min(int(days), MAX_AUDIT_DAYS))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    resource_ids = [str(r) for r in session.exec(
        select(IssuedResource.id).where(IssuedResource.group_id == team_id)).all()]
    tid = str(team_id)
    rows = session.exec(
        select(AuditLog).where(
            AuditLog.at >= since,
            or_(
                (AuditLog.target_type == "group") & (AuditLog.target_id == tid),
                (AuditLog.target_type == "issued_resource") & (AuditLog.target_id.in_(resource_ids)),  # type: ignore[attr-defined]
                AuditLog.details["group_id"].astext == tid,  # type: ignore[index]
            ),
        ).order_by(AuditLog.at.desc()).limit(MAX_AUDIT_ROWS)  # type: ignore[attr-defined]
    ).all()
    names = _names(session, [a.actor_id for a in rows])
    return {"status": "ok", "team_id": tid, "days": days, "entries": [
        {"at": a.at.isoformat(timespec="minutes"), "action": a.action,
         "by": names.get(a.actor_id, "unknown") if a.actor_id else "system",
         "target": f"{a.target_type} {a.target_id}",
         "details": {k: v for k, v in (a.details or {}).items() if k != "group_id"}}
        for a in rows]}


_PROPOSAL_ACTION = {"propose_pod_stop": "stop a pod", "propose_key_disable": "disable a key",
                    "propose_budget_change": "move budget between teams"}


def tool_get_recent_alerts(session: Session, team_id: uuid.UUID, days: int = 30) -> dict:
    """The warnings one team received (from the budget assistant or the automatic budget checks)
    and what the budget assistant proposed about it, with the full reason and whether a person
    approved or rejected it. Newest first. A budget move shows on both teams it involves."""
    days = max(1, min(int(days), MAX_AUDIT_DAYS))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    tid = str(team_id)
    notes = session.exec(
        select(Notification).where(Notification.group_id == team_id, Notification.created_at >= since)
        .order_by(Notification.created_at.desc()).limit(MAX_ALERT_ROWS)  # type: ignore[attr-defined]
    ).all()
    props = session.exec(
        select(Escalation).where(
            Escalation.created_at >= since,
            or_(Escalation.group_id == team_id,
                (Escalation.kind == "propose_budget_change")
                & (Escalation.payload["to_team_id"].astext == tid)),  # type: ignore[index]
        ).order_by(Escalation.created_at.desc()).limit(MAX_ALERT_ROWS)  # type: ignore[attr-defined]
    ).all()

    res_ids = [u for u in (_uuid(p.target) for p in props if p.kind != "propose_budget_change") if u]
    resources = {r.id: r for r in session.exec(
        select(IssuedResource).where(IssuedResource.id.in_(res_ids))).all()} if res_ids else {}  # type: ignore[attr-defined]
    team_ids = {_uuid(v) for p in props if p.kind == "propose_budget_change"
                for v in ((p.payload or {}).get("from_team_id"), (p.payload or {}).get("to_team_id"))}
    teams = {g.id: g.name for g in session.exec(
        select(Group).where(Group.id.in_({t for t in team_ids if t}))).all()} if team_ids - {None} else {}  # type: ignore[attr-defined]
    names = _names(session, [p.decided_by for p in props] + [r.user_id for r in resources.values()])

    def about(p: Escalation) -> str:
        if p.kind == "propose_budget_change":
            pl = p.payload or {}
            return (f"${pl.get('amount_usd')} from {teams.get(_uuid(pl.get('from_team_id')), 'a team')}"
                    f" to {teams.get(_uuid(pl.get('to_team_id')), 'a team')}")
        r = resources.get(_uuid(p.target))
        if r is None:
            return p.target
        what = "pod" if r.provider.value == "runpod" else "key"
        return f"{names.get(r.user_id, 'a member')}'s {r.provider.value} {what} ({p.target})"

    return {"status": "ok", "team_id": tid, "days": days,
            "warnings": [{"at": n.created_at.isoformat(timespec="minutes"), "level": n.level,
                          "message": n.message, "read_by_team": n.read} for n in notes],
            "proposals": [{"at": p.created_at.isoformat(timespec="minutes"),
                           "action": _PROPOSAL_ACTION.get(p.kind, p.kind), "about": about(p),
                           "reason": p.reason, "status": p.status,
                           "decided_by": names.get(p.decided_by) if p.decided_by else None,
                           "decided_at": p.decided_at.isoformat(timespec="minutes") if p.decided_at else None,
                           "decision_note": p.note or None} for p in props]}


def _period_or_now(period: str | None) -> str | None:
    """'YYYY-MM', this month when left out, None when it doesn't look like a month."""
    period = period or period_of(datetime.now(timezone.utc))
    return period if len(period) == 7 and period[4] == "-" else None


def tool_get_spend_by_account(session: Session, department_ids: set[uuid.UUID],
                              professor_ids: set[uuid.UUID], period: str | None = None) -> dict:
    """Department tool: one month's spend grouped by provider account (OpenRouter or RunPod
    credential). Only this department's accounts: the ones it owns (billable: it pays and bills
    the professor) and the ones its professors own (observed: the professor pays). Accounts of
    other departments never appear. Biggest spender first; an active account with no spend
    still appears with $0, a revoked one only if it spent that month."""
    period = _period_or_now(period)
    if period is None:
        return {"status": "failed", "detail": "period must look like 2026-12"}
    conds = []
    if department_ids:
        conds.append((ProviderCredential.owner_type == OwnerType.department)
                     & ProviderCredential.owner_id.in_(department_ids))  # type: ignore[attr-defined]
    if professor_ids:
        conds.append((ProviderCredential.owner_type == OwnerType.professor)
                     & ProviderCredential.owner_id.in_(professor_ids))  # type: ignore[attr-defined]
    creds = {c.id: c for c in session.exec(select(ProviderCredential).where(or_(*conds))).all()} if conds else {}

    spend: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    by_team: dict[uuid.UUID, dict[uuid.UUID | None, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    if creds:
        for e in session.exec(select(LedgerEntry).where(
                LedgerEntry.period == period, LedgerEntry.type == LedgerType.spend,
                LedgerEntry.credential_id.in_(list(creds)))).all():  # type: ignore[attr-defined]
            spend[e.credential_id] += -e.amount
            by_team[e.credential_id][e.group_id] += -e.amount

    team_names = {g.id: g.name for g in session.exec(select(Group).where(
        Group.id.in_({gid for teams in by_team.values() for gid in teams if gid}))).all()} if by_team else {}  # type: ignore[attr-defined]
    dept_names = {d.id: d.name for d in session.exec(
        select(Department).where(Department.id.in_(department_ids))).all()} if department_ids else {}  # type: ignore[attr-defined]
    prof_users = {p.id: p.user_id for p in session.exec(
        select(Professor).where(Professor.id.in_(professor_ids))).all()} if professor_ids else {}  # type: ignore[attr-defined]
    prof_names = _names(session, prof_users.values())

    accounts = []
    for cid, c in creds.items():
        if c.status.value != "active" and cid not in spend:
            continue
        dept = c.owner_type == OwnerType.department
        accounts.append({
            "account_id": str(cid), "name": c.label, "provider": c.provider.value,
            "owner": "department" if dept else "professor",
            "owned_by": dept_names.get(c.owner_id) if dept else prof_names.get(prof_users.get(c.owner_id)),
            "billing": "billable" if dept else "observed", "status": c.status.value,
            "spent_usd": _money(spend.get(cid, Decimal(0))),
            "spent_by_team": sorted(({"team": team_names.get(gid, "no team"), "spent_usd": _money(v)}
                                     for gid, v in by_team[cid].items()), key=lambda t: -t["spent_usd"])[:MAX_TEAMS_PER_ACCOUNT]
            if cid in by_team else [],
            "teams_not_shown": max(len(by_team[cid]) - MAX_TEAMS_PER_ACCOUNT, 0) if cid in by_team else 0,
        })
    accounts.sort(key=lambda a: (-a["spent_usd"], a["name"]))

    def total(kind: str | None = None) -> float:
        return _money(sum((spend[cid] for cid, c in creds.items() if cid in spend and (
            kind is None or (c.owner_type == OwnerType.department) == (kind == "billable"))), Decimal(0)))

    # The totals come first: the loop cuts a long tool result at its end, and with many teams the
    # account list is long (scale test, Dec 4: the model never saw the totals and added up a part).
    def by_provider(provider: str) -> float:
        return _money(sum((spend[cid] for cid, c in creds.items()
                           if cid in spend and c.provider.value == provider), Decimal(0)))

    # The provider totals come first and are named as totals: the chat once added the accounts up
    # itself and got OpenRouter wrong (dev set, Dec 5).
    return {"status": "ok", "period": period,
            "openrouter_total_usd": by_provider("openrouter"), "runpod_total_usd": by_provider("runpod"),
            "total_spent_usd": total(),
            "billable_spent_usd": total("billable"), "observed_spent_usd": total("observed"),
            "billable_percent": round(total("billable") / total() * 100, 1) if total() else None,
            "account_count": len(accounts), "accounts": accounts}


# ---------------------------------------------------------------- what happened, across all teams
# The same lines as the dashboards' Recent activity (app/insight/activity.py), so whatever the
# analyst says about who did what can be found there word for word.
ACTIVITY_KINDS: dict[str, tuple[str, ...]] = {
    "pods": ("pod.",),
    "keys": ("key.",),
    "money": ("ledger.adjustment", "budget."),
    "access": ("access_request.", "member."),
    "assistant": ("escalation.", "notification.warn"),
    "department": ("professor.", "credential.", "grant."),
}
MAX_ACTIVITY_ROWS = 40


ACTIVITY_PERIODS = ("this_month", "last_month", "last_7_days", "last_30_days", "last_90_days")


def _period_window(period: str, now: datetime) -> tuple[datetime, datetime, int] | None:
    """(start, end, days to read back) of a named period. "this_month" starts on the 1st: the chat
    read "this month" as 30 days and listed a stop from the month before (Dec 5)."""
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if period == "this_month":
        start, end = month_start, now
    elif period == "last_month":
        end = month_start
        start = (month_start - timedelta(days=1)).replace(day=1)
    elif period in ("last_7_days", "last_30_days", "last_90_days"):
        start, end = now - timedelta(days=int(period.split("_")[1])), now
    else:
        return None
    return start, end, max(1, min(MAX_AUDIT_DAYS, (now - start).days + 1))


def tool_recent_activity(session: Session, me: CurrentUser, allowed: set[uuid.UUID], what: str = "all",
                         period: str = "this_month", team_id: uuid.UUID | None = None) -> dict:
    """Who did what in the asker's teams (and, for the department, above them), newest first,
    with a count per action so "how many pods were stopped" is read, not counted."""
    from app.insight.activity import build_activity  # here: insight imports the access layer

    if what not in ("all", *ACTIVITY_KINDS):
        return {"status": "failed", "detail": f"what must be one of: all, {', '.join(ACTIVITY_KINDS)}"}
    now = datetime.now(timezone.utc)
    window = _period_window(period, now)
    if window is None:
        return {"status": "failed", "detail": f"period must be one of: {', '.join(ACTIVITY_PERIODS)}"}
    start, end, days = window
    ids = {team_id} if team_id is not None else allowed
    teams = {g.id: g for g in session.exec(select(Group).where(Group.id.in_(ids))).all()} if ids else {}  # type: ignore[attr-defined]
    dept = set(me.admin_department_ids) if me.is_admin and team_id is None and what in ("all", "department") else set()
    profs = set(session.exec(select(Professor.id).where(
        Professor.department_id.in_(dept))).all()) if dept else set()  # type: ignore[attr-defined]
    lines = build_activity(session, teams=teams, days=days, limit=500, department_ids=dept or None,
                           professor_ids=profs)
    actions = {row.id: row.action for row in session.exec(
        select(AuditLog).where(AuditLog.id.in_([ln.id for ln in lines]))).all()} if lines else {}  # type: ignore[attr-defined]
    prefixes = ACTIVITY_KINDS.get(what)
    rows = [(ln, actions.get(ln.id, "")) for ln in lines if start <= ln.at < end]
    if prefixes:
        rows = [(ln, a) for ln, a in rows if a.startswith(prefixes)]
    counts: dict[str, int] = defaultdict(int)
    for _, a in rows:
        counts[ACTION_WORDS.get(a, a)] += 1
    return {"status": "ok", "period": period, "from": start.date().isoformat(), "to": end.date().isoformat(),
            "what": what, "events": len(rows),
            "count_by_action": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            "shown_on_the_dashboard_in": "Recent activity",
            "lines": [{"at": ln.at.isoformat(timespec="minutes"), "action": ACTION_WORDS.get(a, a), "text": ln.text,
                       "team": ln.team_name, "professor": ln.professor_name, "by": ln.by}
                      for ln, a in rows[:MAX_ACTIVITY_ROWS]],
            "lines_not_shown": max(0, len(rows) - MAX_ACTIVITY_ROWS)}


# Plain names for the actions, so a stop is never read as a delete.
ACTION_WORDS = {
    "pod.launch": "pod launched", "pod.start": "pod started", "pod.stop": "pod stopped (disk kept)",
    "pod.terminate": "pod deleted (disk gone)", "pod.stale_warn": "stopped pod warned to save its files",
    "key.issue": "key issued", "key.revoke": "key revoked", "key.disable": "key disabled",
    "key.cap": "key capped", "key.reopen": "key re-opened",
    "ledger.adjustment": "top-up or correction", "budget.update": "budget changed",
    "budget.warn": "team warned at 80%", "budget.exhausted": "team budget used up",
    "access_request.create": "access requested", "access_request.approve": "access approved",
    "access_request.reject": "access rejected", "member.add": "member added", "member.remove": "member removed",
    "member.suspend": "member suspended", "member.reactivate": "member reactivated",
    "escalation.create": "budget assistant proposal", "escalation.approve": "proposal approved or acknowledged",
    "escalation.reject": "proposal rejected", "escalation.resolve": "warning resolved on its own",
    "notification.warn": "team warned by the budget assistant",
    "professor.add": "professor added", "professor.remove": "professor removed",
    "credential.add": "account added", "credential.revoke": "account revoked", "credential.grant": "account granted",
    "grant.update": "account limit changed", "grant.revoke": "account grant ended",
    "grant.warn": "80% of an account limit used", "grant.exhausted": "account limit reached",
    "group.create": "team created", "group.rename": "team renamed", "group.delete": "team deleted",
}


# ---------------------------------------------------------------- differences, done in code
def _spent(session: Session, team_ids: set[uuid.UUID], period: str) -> Decimal:
    if not team_ids:
        return Decimal(0)
    return -sum((a for a in session.exec(select(LedgerEntry.amount).where(
        LedgerEntry.period == period, LedgerEntry.type == LedgerType.spend,
        LedgerEntry.group_id.in_(team_ids))).all()), Decimal(0))  # type: ignore[attr-defined]


def tool_compare_spend(session: Session, allowed: set[uuid.UUID], team_a: str = "all", team_b: str | None = None,
                       month_a: str | None = None, month_b: str | None = None,
                       professor_a: str | None = None, professor_b: str | None = None,
                       professors: set[uuid.UUID] | None = None) -> dict:
    """Spend of A and of B, and how much more A spent than B. A and B are each a team (or "all"
    for every team the asker sees), or for the department a professor (all his teams), in a month.
    Leave team_b out to compare one team across two months; leave month_b out to compare two teams
    in the same month."""
    now = datetime.now(timezone.utc)

    def month(m: str | None) -> str | None:
        if m in (None, "", "this_month"):
            return period_of(now)
        if m == "last_month":
            return prev_period(period_of(now))
        return _period_or_now(m)

    month_a = month(month_a)
    month_b = month(month_b) if month_b not in (None, "") else month_a
    if month_a is None or month_b is None:
        return {"status": "failed", "detail": "months are this_month, last_month or YYYY-MM"}
    names = {g.id: g.name for g in session.exec(select(Group).where(Group.id.in_(allowed))).all()} if allowed else {}  # type: ignore[attr-defined]

    def side(team: str | None) -> tuple[str, set[uuid.UUID]] | None:
        if team in (None, "all"):
            return "all your teams", set(allowed)
        gid = _uuid(team)
        return (names[gid], {gid}) if gid in allowed else None

    def prof_side(pid_text: str) -> tuple[str, set[uuid.UUID]] | None:
        pid = _uuid(pid_text)
        if pid is None or pid not in (professors or set()):
            return None
        prof = session.get(Professor, pid)
        who = _names(session, [prof.user_id]).get(prof.user_id, "the professor") if prof else "the professor"
        teams = {g.id for g in session.exec(select(Group).where(Group.professor_id == pid)).all()} & set(allowed)
        return f"{who}'s teams", teams

    if (professor_a or professor_b) and not professors:
        return {"status": "failed", "detail": "comparing professors is for the department only"}
    a = prof_side(professor_a) if professor_a else side(team_a)
    b = (prof_side(professor_b) if professor_b else
         prof_side(professor_a) if professor_a and team_b is None else side(team_b if team_b is not None else team_a))
    if (professor_a and a is None) or (professor_b and b is None):
        return {"status": "failed", "detail": "not found: no such professor in your department. Call list_professors."}
    if a is None or b is None:
        return {"status": "failed", "detail": "not found: no such team among the teams you can see. Call list_my_teams."}
    if a[1] == b[1] and month_a == month_b:
        # The chat compared this month with itself and answered "the same both months" (dev set, Dec 5).
        return {"status": "failed", "detail": "A and B are the same. Give team_b or professor_b to compare two "
                                              "things, or month_b (for example \"last_month\") to compare two months."}
    spent_a, spent_b = _spent(session, a[1], month_a), _spent(session, b[1], month_b)
    diff = spent_a - spent_b
    return {"status": "ok",
            "a": {"what": a[0], "month": month_a, "spent_usd": _money(spent_a)},
            "b": {"what": b[0], "month": month_b, "spent_usd": _money(spent_b)},
            "a_minus_b_usd": _money(diff),
            "change_percent": round(float(diff / spent_b * 100), 1) if spent_b else None}


# ---------------------------------------------------------------- department: account limits
def tool_account_limits(session: Session, department_ids: set[uuid.UUID]) -> dict:
    """Department tool: every professor's monthly limit on each department account (the grant
    ceiling, shown under "Department accounts"), what his teams spent through it this month and
    what is left. limit_reached: his keys on it are capped and his pods on it stopped."""
    from app.budget.grants import grant_spent_this_month  # here: avoids an import cycle
    from app.models import CredentialGrant, CredentialStatus, GrantStatus

    period = period_of(datetime.now(timezone.utc))
    creds = {c.id: c for c in session.exec(select(ProviderCredential).where(
        ProviderCredential.owner_type == OwnerType.department,
        ProviderCredential.owner_id.in_(department_ids),  # type: ignore[attr-defined]
        ProviderCredential.status == CredentialStatus.active)).all()} if department_ids else {}
    grants = session.exec(select(CredentialGrant).where(
        CredentialGrant.credential_id.in_(list(creds)), CredentialGrant.status == GrantStatus.active)).all() if creds else []  # type: ignore[attr-defined]
    prof_users = {p.id: p.user_id for p in session.exec(select(Professor)).all()} if grants else {}
    names = _names(session, prof_users.values())
    rows = []
    for g in grants:
        spent = grant_spent_this_month(session, g, period)
        limit = g.ceiling_usd
        rows.append({
            "professor": names.get(prof_users.get(g.professor_id)), "account": creds[g.credential_id].label,
            "provider": creds[g.credential_id].provider.value,
            "monthly_limit_usd": _money(limit) if limit is not None else None,
            "spent_this_month_usd": _money(spent),
            "left_usd": _money(limit - spent) if limit is not None else None,
            "share_used": round(float(spent / limit), 3) if limit else None,
            "limit_reached": limit is not None and spent >= limit,
        })
    rows.sort(key=lambda r: (r["share_used"] is None, -(r["share_used"] or 0.0), r["professor"] or ""))
    return {"status": "ok", "period": period, "grants": len(rows),
            "limits_reached": sum(1 for r in rows if r["limit_reached"]),
            "shown_on_the_dashboard_in": "Department accounts", "limits": rows}


# ---------------------------------------------------------------- the schemas the model sees
def _fn(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    props = props or {}
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props,
                       "required": list(props) if required is None else required,
                       "additionalProperties": False}}}


_TEAM = {"team_id": {"type": "string", "description": "Team id from list_my_teams."}}
SCHEMAS = {
    "list_my_teams": _fn("list_my_teams", "The teams you can answer about, with their ids. Call it first when the question names a team."),
    "get_budgets": _fn("get_budgets", "One team's budget this month: funded_usd (money given), spent_usd, remaining_usd (money left), percent used.", _TEAM),
    "get_usage": _fn("get_usage", "One team's spend per key and pod, the last 7 days and the biggest spend drivers.", _TEAM),
    "forecast_spend": _fn("forecast_spend", "One team's projected spend at the end of the month and when money runs out.", _TEAM),
    "detect_spend_anomalies": _fn("detect_spend_anomalies", "Keys or pods of one team whose latest day of spend jumped far above normal.", _TEAM),
    "get_ledger": _fn("get_ledger", "One team's money for one month, by kind: top_ups_and_corrections (made by a person, with notes), monthly_budget, rolled_over (from last month), and spend per key or pod.",
                      {**_TEAM, "period": {"type": "string", "description": "Month as YYYY-MM. Leave it out for this month."}},
                      required=["team_id"]),
    "get_audit_trail": _fn("get_audit_trail", "Raw audit log of ONE team, for details recent_activity leaves out. For who did what across your teams, use recent_activity.",
                           {**_TEAM, "days": {"type": "integer", "description": "How many days back, 1 to 90. Default 30."}},
                           required=["team_id"]),
    "get_recent_alerts": _fn("get_recent_alerts", "Warnings one team received (from the budget assistant or the automatic budget checks) and what the budget assistant proposed about it (stop a pod, disable a key, move budget), with the full reason and whether a person approved or rejected it. Newest first.",
                             {**_TEAM, "days": {"type": "integer", "description": "How many days back, 1 to 90. Default 30."}},
                             required=["team_id"]),
    "list_professors": _fn("list_professors", "The department's professors with their ids and how many teams each has, most teams first. professor_count and team_count are the totals."),
    "get_professor_budget": _fn("get_professor_budget", "One professor: budget_ceiling_usd (his monthly budget from the department; null = tracking only), allocated to his teams, spent, projected month total.",
                                {"professor_id": {"type": "string", "description": "Professor id from list_professors."}}),
    "get_spend_by_account": _fn("get_spend_by_account", "Spend for one month per provider account (OpenRouter or RunPod), biggest first. Totals first: openrouter_total_usd, runpod_total_usd, total_spent_usd, billable_spent_usd, observed_spent_usd, billable_percent; then each account.",
                                {"period": {"type": "string", "description": "Month as YYYY-MM. Leave it out for this month."}},
                                required=[]),
    "teams_at_risk": _fn("teams_at_risk", "ALL your teams at once, checked against their spending rate. at_risk_count = how many run out of money before the month ends; teams = those teams, soonest first; closest_to_running_out = the team nearest to running out, even when at_risk_count is 0."),
    "spend_by_team": _fn("spend_by_team", "ALL your teams at once: how much each spent in one month, biggest first, with the total. no_spend lists the teams that spent nothing. Use it for 'who spent the most', 'which spent nothing' and 'list every team and its spend'.",
                         {"period": {"type": "string", "description": "Month as YYYY-MM. Leave it out for this month."}},
                         required=[]),
    "spend_jumps": _fn("spend_jumps", "ALL your teams at once: the teams with a key or pod whose spend suddenly jumped, biggest jump first. A team that is not listed had no jump."),
    "professor_budgets": _fn("professor_budgets", "ALL professors at once, with department totals first. Per professor: budget_ceiling_usd (null = tracking only), spent, share of the ceiling spent, projected month total, billable and observed spend, team count. near_ceiling = the professors at 80% of their ceiling or projected to pass it. bill_each_professor = what to bill each professor this month."),
    "recent_activity": _fn("recent_activity", "Who did what, newest first, across all your teams (one team with team_id): the same lines as Recent activity on the dashboard, with count_by_action. Stopped and deleted pods are separate actions.",
                           {"what": {"type": "string", "enum": ["all", *ACTIVITY_KINDS],
                                     "description": "pods, keys, money (top-ups, budget changes), access (requests, members), assistant (proposals, warnings), department (professors, accounts, account limits), or all."},
                            "period": {"type": "string", "enum": list(ACTIVITY_PERIODS),
                                       "description": "this_month (from the 1st, the default), last_month, or the last 7, 30 or 90 days. \"This week\" or \"recently\" is last_7_days."},
                            "team_id": {"type": "string", "description": "Only this team. Leave it out for all your teams."}},
                           required=[]),
    # Three small tools instead of one with six optional arguments: the chat mixed them up, comparing
    # one team this month with another team last month (dev set, Dec 5). Each does one comparison.
    "compare_teams": _fn("compare_teams", "How much more one team spent than another in the same month. Returns a, b and a_minus_b_usd.",
                         {"team_a": {"type": "string", "description": "Team id from list_my_teams."},
                          "team_b": {"type": "string", "description": "Team id from list_my_teams."},
                          "month": {"type": "string", "description": "this_month (the default), last_month or YYYY-MM."}},
                         required=["team_a", "team_b"]),
    "compare_months": _fn("compare_months", "How much more was spent this month than last month (or between two months you name), for all your teams together or for one team. Returns a (the later month), b and a_minus_b_usd (negative = less this month).",
                          {"team_id": {"type": "string", "description": "One team id. Leave it out for all your teams together."},
                           "month_a": {"type": "string", "description": "this_month (the default) or YYYY-MM."},
                           "month_b": {"type": "string", "description": "last_month (the default) or YYYY-MM."}},
                          required=[]),
    "compare_professors": _fn("compare_professors", "How much more one professor's teams spent than another professor's teams in the same month. Returns a, b and a_minus_b_usd.",
                              {"professor_a": {"type": "string", "description": "Professor id from list_professors."},
                               "professor_b": {"type": "string", "description": "Professor id from list_professors."},
                               "month": {"type": "string", "description": "this_month (the default), last_month or YYYY-MM."}},
                              required=["professor_a", "professor_b"]),
    "account_limits": _fn("account_limits", "Each professor's monthly limit on each department account (shown under Department accounts): limit, spent this month, left, and limit_reached."),
}
TEAM_TOOLS = ["list_my_teams", "get_budgets", "get_usage", "forecast_spend", "detect_spend_anomalies",
              "get_ledger", "get_audit_trail", "get_recent_alerts",
              "teams_at_risk", "spend_by_team", "spend_jumps", "recent_activity", "compare_teams", "compare_months"]
DEPARTMENT_TOOLS = ["list_professors", "get_professor_budget", "get_spend_by_account", "professor_budgets",
                    "account_limits", "compare_professors"]


def tool_names_for(me: CurrentUser) -> list[str]:
    return TEAM_TOOLS + (DEPARTMENT_TOOLS if me.is_admin else [])


# ---------------------------------------------------------------- the guard
_TEAM_TOOL_FNS: dict[str, Callable[..., dict]] = {
    "get_budgets": tool_get_budgets, "get_usage": tool_get_usage, "forecast_spend": tool_forecast_spend,
    "detect_spend_anomalies": tool_detect_spend_anomalies,
}


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _clear_names(tool: str, result: dict) -> dict:
    """What the model reads. `balance_usd` is the money a team was FUNDED this month, but it sounds
    like the money left, and the chat answered "$50.00 remaining" when $9.00 was left (chat
    evaluation, Dec 4). The analyst sees `funded_usd` instead; `remaining_usd` is what is left.
    Only the analyst's copy changes: the workflow and the budget agent still read `balance_usd`."""
    if tool in ("get_budgets", "forecast_spend") and isinstance(result, dict) and "balance_usd" in result:
        return {("funded_usd" if k == "balance_usd" else k): v for k, v in result.items()}
    # The shared tool calls the professor's monthly BUDGET ceiling "grant_ceiling_usd", which the chat
    # mixed up with the limit on a department account (Dec 5). The analyst sees what it is.
    if tool == "get_professor_budget" and isinstance(result, dict):
        rename = {"grant_ceiling_usd": "budget_ceiling_usd", "pct_of_ceiling_spent": "share_of_ceiling_spent",
                  "projected_demand_usd": "projected_month_total_usd"}
        return {rename.get(k, k): v for k, v in result.items()}
    return result


class AnalystServer:
    """server.call(name, **args) for the agent loop, with the scope checks in front."""

    def __init__(self, session: Session, me: CurrentUser):
        self.session = session
        self.me = me
        self.tools = set(tool_names_for(me))
        self.groups = allowed_group_ids(session, me)
        self.professors = allowed_professor_ids(session, me)
        self.departments = set(me.admin_department_ids) if me.is_admin else set()

    def schemas(self) -> list[dict]:
        return [SCHEMAS[n] for n in tool_names_for_set(self.tools)]

    def call(self, name: str, **args: Any) -> dict:
        if name not in self.tools:
            return {"status": "failed", "detail": f"tool '{name}' is not available to you"}
        try:
            return self._with_scope(name, _clear_names(name, self._call(name, **args)))
        except TypeError:
            raise  # bad arguments: the loop tells the model
        except Exception as exc:  # a tool bug must not crash the answer
            return {"status": "failed", "detail": f"{name} failed: {type(exc).__name__}"}

    # The tools that cover all of the asker's teams say, for a professor, that these are only his own:
    # asked for "all professors' spend", the chat listed his teams as if they were everyone's (dev set,
    # Dec 5). With the fact in the result, it reads it instead of having to remember a rule.
    ALL_TEAMS_TOOLS = ("list_my_teams", "spend_by_team", "teams_at_risk", "spend_jumps", "recent_activity", "compare_months")

    def _with_scope(self, name: str, result: dict) -> dict:
        if self.me.is_admin or name not in self.ALL_TEAMS_TOOLS or result.get("status") != "ok":
            return result
        mine = len(self.groups)
        return {"status": "ok",
                "scope": f"only your own {mine} team{'s' if mine != 1 else ''}; other professors' teams are not visible to you",
                **{k: v for k, v in result.items() if k != "status"}}

    def _team(self, team_id: Any) -> uuid.UUID | None:
        gid = _uuid(team_id)
        return gid if gid in self.groups else None

    def _call(self, name: str, **args: Any) -> dict:
        if name == "list_my_teams":
            return tool_list_my_teams(self.session, self.groups, **args)
        if name == "list_professors":
            return tool_list_professors(self.session, self.professors, **args)
        if name == "get_professor_budget":
            pid = _uuid(args.pop("professor_id", None))
            if pid not in self.professors:
                return {"status": "failed", "detail": "not found: no such professor in your department"}
            return tool_get_professor_budget(self.session, str(pid), **args)
        if name == "get_spend_by_account":
            return tool_get_spend_by_account(self.session, self.departments, self.professors, **args)
        if name == "professor_budgets":
            return tool_professor_budgets(self.session, self.professors, **args)
        if name == "teams_at_risk":
            return tool_teams_at_risk(self.session, self.groups, **args)
        if name == "spend_by_team":
            return tool_spend_by_team(self.session, self.groups, **args)
        if name == "spend_jumps":
            return tool_spend_jumps(self.session, self.groups, **args)
        if name == "compare_teams":
            return tool_compare_spend(self.session, self.groups, team_a=args.get("team_a"), team_b=args.get("team_b"),
                                      month_a=args.get("month"), month_b=args.get("month"))
        if name == "compare_months":
            team = args.get("team_id") or "all"
            return tool_compare_spend(self.session, self.groups, team_a=team, team_b=team,
                                      month_a=args.get("month_a") or "this_month", month_b=args.get("month_b") or "last_month")
        if name == "compare_professors":
            return tool_compare_spend(self.session, self.groups, professor_a=args.get("professor_a"),
                                      professor_b=args.get("professor_b"), month_a=args.get("month"),
                                      month_b=args.get("month"), professors=self.professors)
        if name == "account_limits":
            return tool_account_limits(self.session, self.departments, **args)
        if name == "recent_activity":
            team = args.pop("team_id", None)
            gid = self._team(team) if team is not None else None
            if team is not None and gid is None:
                return {"status": "failed", "detail": "not found: no such team among the teams you can see. Call list_my_teams."}
            return tool_recent_activity(self.session, self.me, self.groups, team_id=gid, **args)

        gid = self._team(args.pop("team_id", None))
        if gid is None:
            return {"status": "failed", "detail": "not found: no such team among the teams you can see. Call list_my_teams."}
        if name == "get_ledger":
            return tool_get_ledger(self.session, gid, **args)
        if name == "get_audit_trail":
            return tool_get_audit_trail(self.session, gid, **args)
        if name == "get_recent_alerts":
            return tool_get_recent_alerts(self.session, gid, **args)
        return _TEAM_TOOL_FNS[name](self.session, str(gid), **args)


def tool_names_for_set(tools: set[str]) -> list[str]:
    return [n for n in TEAM_TOOLS + DEPARTMENT_TOOLS if n in tools]