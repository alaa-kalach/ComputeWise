"""Recent activity: what happened lately, in plain words, from the audit log.

Two views, same rules:
    professor    his own teams, their keys and pods (GET /activity)
    department   every team of the admin's department(s), plus what only the department does:
                 professors added or removed, their budgets, accounts and grants, grant ceilings
                 reached, the balance check (GET /activity?view=department, optional
                 professor_id to see one professor)

Each line says WHO it was about and HOW MUCH, not only what kind of thing happened: "Topped up
by $20.00: demo week", "Stopped Omar Haddad's pod (RTX A4000): team budget: less than 5 minutes
left". The analyst reads the same audit log, so whatever it says about who did what can be
checked here. Anything not listed in ACTIONS (syncs, logins, limit tweaks) is left out on purpose.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from sqlalchemy import or_
from sqlmodel import Session, select

from app.models import (
    AuditLog,
    CredentialGrant,
    Escalation,
    Group,
    IssuedResource,
    Notification,
    Professor,
    ProviderCredential,
    User,
)

ACTIVITY_RANGES = (1, 7, 30, 90)  # days; 90 = as far back as the analyst reads
ACTIVITY_DAYS = 30
MAX_ROWS = 100

PROVIDER = {"openrouter": "OpenRouter", "runpod": "RunPod"}
PROPOSAL = {
    "propose_pod_stop": "stop a pod",
    "propose_key_disable": "disable a key",
    "propose_budget_change": "move budget between teams",
    "propose_pod_terminate": "delete a long-stopped pod",
    "escalate_to_department": "a heads-up for the department",
}

# Actions about one team (or its keys and pods): both views.
TEAM_ACTIONS = {
    "access_request.create", "access_request.approve", "access_request.reject",
    "key.issue", "key.disable", "key.revoke", "key.cap", "key.reopen",
    "pod.launch", "pod.start", "pod.stop", "pod.terminate", "pod.stale_warn",
    "ledger.adjustment", "budget.update", "budget.warn", "budget.exhausted",
    "member.add", "member.remove", "member.suspend", "member.reactivate",
    "group.create", "group.rename", "group.delete",
    "escalation.create", "escalation.approve", "escalation.reject",
    "notification.warn",
}
# Actions only the department view shows.
DEPARTMENT_ACTIONS = {
    "professor.add", "professor.remove", "budget.update",
    "credential.add", "credential.revoke", "credential.grant", "grant.update", "grant.revoke",
    "grant.warn", "grant.exhausted",
    "escalation.create", "escalation.approve", "escalation.reject", "escalation.resolve",
}


@dataclass
class Line:
    id: uuid.UUID
    at: datetime
    text: str
    group_id: uuid.UUID | None
    team_name: str | None
    professor_name: str | None
    by: str


# ====================================================================== formatting helpers
def _usd(x: Any) -> str:
    try:
        d = Decimal(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return "?"
    sign = "-" if d < 0 else ""
    return f"{sign}${abs(d):,.2f}"


def _uuid(x: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(x))
    except (TypeError, ValueError):
        return None


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class _Names:
    """Looked up once per request: people, professors, teams, keys and pods, accounts."""

    def __init__(self, session: Session, rows: list[AuditLog]) -> None:
        self.session = session
        user_ids: set[uuid.UUID] = {a.actor_id for a in rows if a.actor_id}
        res_ids = {u for a in rows if a.target_type == "issued_resource" and (u := _uuid(a.target_id))}
        self.resources = {r.id: r for r in session.exec(
            select(IssuedResource).where(IssuedResource.id.in_(res_ids))).all()} if res_ids else {}  # type: ignore[attr-defined]
        user_ids |= {r.user_id for r in self.resources.values()}
        for a in rows:
            if (u := _uuid((a.details or {}).get("user_id"))):
                user_ids.add(u)
            if a.target_type == "member" and (u := _uuid(a.target_id)):
                user_ids.add(u)
        profs = session.exec(select(Professor)).all()
        self.prof_user = {p.id: p.user_id for p in profs}
        user_ids |= set(self.prof_user.values())
        self.users = {u.id: u.name for u in session.exec(
            select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}  # type: ignore[attr-defined]
        self.teams = {g.id: g for g in session.exec(select(Group)).all()}
        self.creds = {c.id: c for c in session.exec(select(ProviderCredential)).all()}
        self.grants = {g.id: g for g in session.exec(select(CredentialGrant)).all()}
        esc_ids = {u for a in rows if a.target_type == "escalation" and (u := _uuid(a.target_id))}
        self.escalations = {e.id: e for e in session.exec(
            select(Escalation).where(Escalation.id.in_(esc_ids))).all()} if esc_ids else {}  # type: ignore[attr-defined]

    def user(self, user_id: Any, default: str = "a member") -> str:
        return self.users.get(_uuid(user_id), default) if user_id else default

    def professor(self, professor_id: Any) -> str:
        pid = _uuid(professor_id)
        return self.users.get(self.prof_user.get(pid), "a professor") if pid else "a professor"

    def account(self, credential_id: Any) -> str:
        c = self.creds.get(_uuid(credential_id))
        return c.label if c else "a department account"

    def thing(self, res: IssuedResource | None) -> str:
        """"Sara Haddad's OpenRouter key" or "Omar's pod (RTX A4000)"."""
        if res is None:
            return "a key or pod"
        whose = f"{self.user(res.user_id)}'s"
        if res.provider.value == "openrouter":
            return f"{whose} OpenRouter key"
        gpu = (res.details or {}).get("gpu_name") or (res.details or {}).get("gpu_type")
        return f"{whose} pod ({gpu})" if gpu else f"{whose} pod"


# ====================================================================== one line of text
def _budget_text(d: dict, n: _Names, target_type: str, target_id: str) -> str:
    new = d.get("new")
    if target_type == "professor":
        who = n.professor(target_id)
        if isinstance(new, dict) and new.get("mode") == "tracking":
            return f"Set {who} to tracking only (no monthly ceiling)"
        amount = new.get("monthly_amount") if isinstance(new, dict) else None
        return f"Set {who}'s budget ceiling to {_usd(amount)} a month" if amount is not None else f"Changed {who}'s budget"
    if target_type == "member":
        who = n.user(target_id)
        return f"Removed {who}'s own limit" if new is None else f"Set {who}'s own limit to {_usd(new)} a month"
    amount = new.get("monthly_amount") if isinstance(new, dict) else None
    return f"Set the team's budget to {_usd(amount)} a month" if amount is not None else "Changed the team's budget"


def _escalation_text(action: str, a: AuditLog, n: _Names) -> str:
    d = a.details or {}
    e = n.escalations.get(_uuid(a.target_id))
    kind = d.get("kind") or (e.kind if e else None)
    what = PROPOSAL.get(kind, "an action")
    if kind == "escalate_to_department":
        issue = ""
        if e is not None:
            first = e.reason.split("\n", 1)[0]
            issue = first.split(":", 1)[1].strip() if first.upper().startswith("ISSUE:") else first
        if action == "escalation.create":
            return f"The budget assistant raised to the department: {issue}" if issue else "The budget assistant raised something to the department"
        if action == "escalation.resolve":
            return "The balance warning closed itself: the accounts now cover the budgets"
        return f"Acknowledged: {issue}" if issue else "Acknowledged a heads-up from the budget assistant"
    if action == "escalation.create":
        return f"The budget assistant proposed to {what}"
    if action == "escalation.approve":
        return f"Approved the budget assistant's proposal to {what}"
    note = (e.note if e else None) or d.get("note")
    return f"Rejected the budget assistant's proposal to {what}" + (f": {note}" if note else "")


def describe(a: AuditLog, n: _Names) -> str:
    d = a.details or {}
    res = n.resources.get(_uuid(a.target_id)) if a.target_type == "issued_resource" else None
    provider = PROVIDER.get(str(d.get("provider") or ""), str(d.get("provider") or "").title() or "provider")
    act = a.action
    texts: dict[str, Callable[[], str]] = {
        "access_request.create": lambda: f"Asked for {provider} access",
        "access_request.approve": lambda: f"Approved {n.user(d.get('user_id'))}'s {provider} access",
        "access_request.reject": lambda: f"Rejected {n.user(d.get('user_id'))}'s {provider} access"
                                         + (f": {d['reason']}" if d.get("reason") else ""),
        "key.issue": lambda: f"Issued {n.thing(res)} (limit {_usd(d.get('limit'))})",
        "key.revoke": lambda: f"Revoked {n.thing(res)}",
        "key.disable": lambda: f"Disabled {n.thing(res)}" + (
            " (its account or grant was revoked)" if d.get("by") == "revocation" else ""),
        "key.cap": lambda: f"Capped {n.thing(res)} at {_usd(d.get('to'))}: no budget left for it",
        "key.reopen": lambda: f"Re-opened {n.thing(res)} (limit {_usd(d.get('to'))})",
        "pod.launch": lambda: (f"Launched a pod ({d.get('gpu') or 'GPU'}, {d.get('cloud') or 'cloud'}, "
                               f"{_usd(d.get('cost_per_hr'))}/h)"),
        "pod.start": lambda: f"Started {n.thing(res)}",
        "pod.stop": lambda: f"Stopped {n.thing(res)}" + (f": {d['reason']}" if d.get("reason") else ""),
        "pod.terminate": lambda: f"Deleted {n.thing(res)} and its disk",
        "pod.stale_warn": lambda: (f"Warned the team that {n.thing(res)} has been stopped "
                                   f"{d.get('stopped_days', 'many')} days: start it and save its files"),
        "ledger.adjustment": lambda: (
            f"Topped up the team by {_usd(d.get('amount'))}" if d.get("kind") == "top_up"
            else f"Corrected the team's balance by {_usd(d.get('amount'))}"
        ) + (f": {d['note']}" if d.get("note") else ""),
        "budget.update": lambda: _budget_text(d, n, a.target_type, a.target_id),
        "budget.warn": lambda: f"The team was warned: {d.get('percent', 80)}% of its {_usd(d.get('funded'))} used",
        "budget.exhausted": lambda: f"The team used all of its {_usd(d.get('funded'))} budget: keys capped, pods stopped",
        "member.add": lambda: f"Added {n.user(d.get('user_id'))} to the team",
        "member.remove": lambda: f"Removed {n.user(d.get('user_id'))} from the team",
        "member.suspend": lambda: f"Suspended {n.user(d.get('user_id'))}",
        "member.reactivate": lambda: f"Reactivated {n.user(d.get('user_id'))}",
        "group.create": lambda: f"Created the team {d.get('name', '')}".rstrip(),
        "group.rename": lambda: f"Renamed the team from {d.get('old_name')} to {d.get('name')}",
        "group.delete": lambda: "Deleted the team" + (
            f"; {_usd(d['returned_usd'])} of budget returned" if d.get("returned_usd") not in (None, 0, "0") else ""),
        "notification.warn": lambda: _warning_text(d, n),
        "professor.add": lambda: f"Added {n.user(d.get('user_id'), 'someone')} as a professor",
        "professor.remove": lambda: f"Removed {n.user(d.get('user_id'), 'someone')} as a professor",
        "credential.add": lambda: f"Added the account {d.get('label') or n.account(a.target_id)}",
        "credential.revoke": lambda: f"Revoked the account {n.account(a.target_id)}: its keys disabled, its pods stopped",
        "credential.grant": lambda: (f"Let {n.professor(d.get('professor_id'))} use {n.account(a.target_id)}"
                                     + (f" (ceiling {_usd(d['ceiling_usd'])} a month)" if d.get("ceiling_usd") is not None
                                        else " (no ceiling)")),
        "grant.update": lambda: (f"Changed {n.professor(d.get('professor_id'))}'s ceiling on {n.account(d.get('credential_id'))}: "
                                 f"{_ceiling(d.get('old_ceiling_usd'))} → {_ceiling(d.get('ceiling_usd'))}"),
        "grant.revoke": lambda: f"Ended {n.professor(d.get('professor_id'))}'s use of {n.account(d.get('credential_id'))}",
        "grant.warn": lambda: (f"{n.professor(d.get('professor_id'))} has used {_usd(d.get('spent'))} of his "
                               f"{_usd(d.get('ceiling'))} monthly ceiling on {n.account(d.get('credential_id'))}"),
        "grant.exhausted": lambda: (f"{n.professor(d.get('professor_id'))} reached his {_usd(d.get('ceiling'))} monthly "
                                    f"ceiling on {n.account(d.get('credential_id'))} ({_usd(d.get('spent'))} spent): "
                                    "his keys on it are capped and his pods on it stopped"),
    }
    if act.startswith("escalation."):
        return _escalation_text(act, a, n)
    make = texts.get(act)
    return make() if make else act


def _ceiling(x: Any) -> str:
    return "no ceiling" if x is None else f"{_usd(x)} a month"


def _warning_text(d: dict, n: _Names) -> str:
    note = n.session.get(Notification, _uuid(d.get("notification_id"))) if d.get("notification_id") else None
    return f"The budget assistant warned the team: {note.message}" if note else "The team was warned about its budget"


# ====================================================================== which rows
def _team_rows(session: Session, teams: dict[uuid.UUID, Group], since: datetime) -> list[AuditLog]:
    if not teams:
        return []
    gids = [str(g) for g in teams]
    res_ids = [str(r) for r in session.exec(
        select(IssuedResource.id).where(IssuedResource.group_id.in_(list(teams)))).all()]  # type: ignore[attr-defined]
    # The budget assistant's proposals: their audit rows name the escalation, not the team.
    esc_ids = [str(e) for e in session.exec(
        select(Escalation.id).where(Escalation.group_id.in_(list(teams)))).all()]  # type: ignore[attr-defined]
    return list(session.exec(
        select(AuditLog).where(
            AuditLog.at >= since,
            AuditLog.action.in_(TEAM_ACTIONS),  # type: ignore[attr-defined]
            or_(
                (AuditLog.target_type == "group") & (AuditLog.target_id.in_(gids)),  # type: ignore[attr-defined]
                (AuditLog.target_type == "issued_resource") & (AuditLog.target_id.in_(res_ids)),  # type: ignore[attr-defined]
                AuditLog.details["group_id"].astext.in_(gids),  # type: ignore[index]
                (AuditLog.target_type == "escalation") & (AuditLog.target_id.in_(esc_ids)),  # type: ignore[attr-defined]
            ),
        )
    ).all())


def _department_rows(session: Session, department_ids: set[uuid.UUID], professor_ids: set[uuid.UUID],
                     since: datetime) -> list[AuditLog]:
    """What happens above the teams: professors, their budgets, accounts and grants, and the
    department's own heads-ups from the budget assistant."""
    creds = [str(c) for c in session.exec(select(ProviderCredential.id).where(
        ProviderCredential.owner_id.in_(department_ids))).all()]  # type: ignore[attr-defined]
    grants = [str(g) for g in session.exec(select(CredentialGrant.id).where(
        CredentialGrant.professor_id.in_(professor_ids))).all()] if professor_ids else []  # type: ignore[attr-defined]
    escalations = [str(e) for e in session.exec(select(Escalation.id).where(
        Escalation.recipient_type == "department",
        Escalation.recipient_id.in_(department_ids))).all()]  # type: ignore[attr-defined]
    profs = [str(p) for p in professor_ids]
    return list(session.exec(
        select(AuditLog).where(
            AuditLog.at >= since,
            AuditLog.action.in_(DEPARTMENT_ACTIONS),  # type: ignore[attr-defined]
            or_(
                (AuditLog.target_type == "professor") & (AuditLog.target_id.in_(profs)),  # type: ignore[attr-defined]
                (AuditLog.target_type == "credential") & (AuditLog.target_id.in_(creds)),  # type: ignore[attr-defined]
                (AuditLog.target_type == "credential_grant") & (AuditLog.target_id.in_(grants)),  # type: ignore[attr-defined]
                (AuditLog.target_type == "escalation") & (AuditLog.target_id.in_(escalations)),  # type: ignore[attr-defined]
            ),
        )
    ).all())


def _professor_of_row(a: AuditLog, n: _Names) -> uuid.UUID | None:
    """The professor a department-level row is about (for the professor filter)."""
    d = a.details or {}
    if a.target_type == "professor":
        return _uuid(a.target_id)
    if a.target_type == "credential_grant":
        g = n.grants.get(_uuid(a.target_id))
        return g.professor_id if g else _uuid(d.get("professor_id"))
    return _uuid(d.get("professor_id"))


def build_activity(session: Session, *, teams: dict[uuid.UUID, Group], days: int, limit: int,
                   department_ids: set[uuid.UUID] | None = None,
                   professor_ids: set[uuid.UUID] | None = None,
                   only_professor: uuid.UUID | None = None) -> list[Line]:
    """Newest first. `teams`: the teams whose activity shows. `department_ids`: add the
    department-level rows of these departments (department view only). `only_professor`: in the
    department view, keep rows about this one professor (his teams, his budget, his grants)."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = _team_rows(session, teams, since)
    if department_ids:
        rows += _department_rows(session, department_ids, professor_ids or set(), since)
    rows = list({r.id: r for r in rows}.values())  # a row can match both
    rows.sort(key=lambda r: _utc(r.at), reverse=True)

    names = _Names(session, rows)
    resource_group = {r.id: r.group_id for r in names.resources.values()}
    out: list[Line] = []
    for a in rows:
        gid: uuid.UUID | None = None
        if a.target_type == "group":
            gid = _uuid(a.target_id)
        elif a.target_type == "issued_resource":
            gid = resource_group.get(_uuid(a.target_id))  # type: ignore[arg-type]
        elif a.target_type == "escalation":
            esc = names.escalations.get(_uuid(a.target_id))  # type: ignore[arg-type]
            gid = esc.group_id if esc else None
        if gid is None:
            gid = _uuid((a.details or {}).get("group_id"))
        if gid is not None and gid not in teams:
            continue  # a row naming a team outside the caller's view
        team = names.teams.get(gid) if gid else None
        prof_id = team.professor_id if team else _professor_of_row(a, names)
        if only_professor is not None and prof_id != only_professor:
            continue
        out.append(Line(
            id=a.id, at=_utc(a.at), text=describe(a, names), group_id=gid,
            team_name=team.name if team else None,
            professor_name=names.professor(prof_id) if prof_id else None,
            by=names.users.get(a.actor_id, "someone") if a.actor_id else "the system",
        ))
        if len(out) >= limit:
            break
    return out
