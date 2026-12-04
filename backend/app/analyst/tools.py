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
from app.budget.ledger import period_of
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
        {"id": str(g.id), "name": g.name, "professor": names.get(profs.get(g.professor_id))} for g in groups
    ]}


def tool_list_professors(session: Session, allowed: set[uuid.UUID]) -> dict:
    profs = session.exec(select(Professor).where(Professor.id.in_(allowed))).all() if allowed else []  # type: ignore[attr-defined]
    names = _names(session, [p.user_id for p in profs])
    return {"status": "ok", "professors": sorted(
        ({"id": str(p.id), "name": names.get(p.user_id)} for p in profs), key=lambda p: p["name"] or "")}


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
    movements, spend = [], defaultdict(Decimal)
    for e in entries:
        if e.type == LedgerType.spend:
            spend[e.resource_id] += -e.amount
            continue
        movements.append({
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
            "movements": movements[-MAX_LEDGER_ROWS:], "spend_by_resource": by_resource,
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
    return {"status": "ok", "period": period, "total_spent_usd": total(),
            "billable_spent_usd": total("billable"), "observed_spent_usd": total("observed"),
            "accounts": accounts}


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
    "get_budgets": _fn("get_budgets", "One team's budget this month: funded, spent, remaining, percent used.", _TEAM),
    "get_usage": _fn("get_usage", "One team's spend per key and pod, the last 7 days and the biggest spend drivers.", _TEAM),
    "forecast_spend": _fn("forecast_spend", "One team's projected spend at the end of the month and when money runs out.", _TEAM),
    "detect_spend_anomalies": _fn("detect_spend_anomalies", "Keys or pods of one team whose latest day of spend jumped far above normal.", _TEAM),
    "get_ledger": _fn("get_ledger", "One team's money for one month: allocations, rollovers, top-ups and corrections WITH their notes, and spend per key or pod.",
                      {**_TEAM, "period": {"type": "string", "description": "Month as YYYY-MM. Leave it out for this month."}},
                      required=["team_id"]),
    "get_audit_trail": _fn("get_audit_trail", "What happened to one team and its keys and pods (stopped, capped, approved, topped up...), who did it and when. Newest first.",
                           {**_TEAM, "days": {"type": "integer", "description": "How many days back, 1 to 90. Default 30."}},
                           required=["team_id"]),
    "get_recent_alerts": _fn("get_recent_alerts", "Warnings one team received (from the budget assistant or the automatic budget checks) and what the budget assistant proposed about it (stop a pod, disable a key, move budget), with the full reason and whether a person approved or rejected it. Newest first.",
                             {**_TEAM, "days": {"type": "integer", "description": "How many days back, 1 to 90. Default 30."}},
                             required=["team_id"]),
    "list_professors": _fn("list_professors", "The professors of your department, with their ids."),
    "get_professor_budget": _fn("get_professor_budget", "Department view of one professor: grant ceiling, given to his teams, spent, projected demand.",
                                {"professor_id": {"type": "string", "description": "Professor id from list_professors."}}),
    "get_spend_by_account": _fn("get_spend_by_account", "Spend for one month grouped by provider account (each OpenRouter or RunPod key of your department or of its professors): name, provider, department- or professor-owned, billable or observed, spend and the teams that spent it. Biggest first.",
                                {"period": {"type": "string", "description": "Month as YYYY-MM. Leave it out for this month."}},
                                required=[]),
    "teams_at_risk": _fn("teams_at_risk", "ALL your teams at once: the ones projected to use more than they were funded this month, soonest to run out first, with money left, projected total and days until the money runs out. A team that is not listed is not at risk. Use it for 'which teams run out of money', 'which runs out first' and 'which teams need a top-up'."),
    "spend_by_team": _fn("spend_by_team", "ALL your teams at once: how much each spent in one month, biggest first, with the total. Use it for 'who spent the most' and 'list every team and its spend'.",
                         {"period": {"type": "string", "description": "Month as YYYY-MM. Leave it out for this month."}},
                         required=[]),
    "spend_jumps": _fn("spend_jumps", "ALL your teams at once: the teams with a key or pod whose spend suddenly jumped, biggest jump first. A team that is not listed had no jump."),
    "professor_budgets": _fn("professor_budgets", "ALL professors of your department at once: grant ceiling, spend, share of the ceiling spent (highest first), billable and observed spend, with the department totals first. Use it for 'who is closest to his ceiling', 'how much should we bill each professor' and billable vs observed totals."),
}
TEAM_TOOLS = ["list_my_teams", "get_budgets", "get_usage", "forecast_spend", "detect_spend_anomalies",
              "get_ledger", "get_audit_trail", "get_recent_alerts",
              "teams_at_risk", "spend_by_team", "spend_jumps"]
DEPARTMENT_TOOLS = ["list_professors", "get_professor_budget", "get_spend_by_account", "professor_budgets"]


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
    return result


class AnalystServer:
    """server.call(name, **args) for the agent loop, with the scope checks in front."""

    def __init__(self, session: Session, me: CurrentUser):
        self.session = session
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
            return _clear_names(name, self._call(name, **args))
        except TypeError:
            raise  # bad arguments: the loop tells the model
        except Exception as exc:  # a tool bug must not crash the answer
            return {"status": "failed", "detail": f"{name} failed: {type(exc).__name__}"}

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