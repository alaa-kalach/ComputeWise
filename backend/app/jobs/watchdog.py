"""The watchdog (B6): the budget rules, applied by the sync job right after it records spend.

    80%    the team gets one warning notification (level "warning")
    <5 min running pods are STOPPED, never terminated (D3), once what is left is less than 5
           minutes of them (their hourly cost x 5/60). The sync only runs every 5 minutes, so
           waiting for 100% lets pods overrun the budget by up to one sync cycle.
    100%   OpenRouter keys are capped at what they have used (limit = usage); the team gets
           one "critical" notification
    always every live key's limit = its usage so far + what its user may still spend (the
           design's formula), so a top-up re-opens capped keys on the next sync
    revoked credential or grant: its keys are disabled and its running pods stopped, at once
           (the revoke hook below) and again on every sync for whatever the hook couldn't reach
    grant ceiling: a professor's monthly limit on one department account (budget/grants.py).
           His keys on it are capped at what is left of it (split between them past 80%, like
           the team budget), and his pods on it stop when less than 5 minutes of them is left.
           The department is told once a month at 80% and at 100% (audit "grant.warn",
           "grant.exhausted"), his teams once at 100%. Raising the ceiling re-arms both.

Hard limits never wait for a human: this is plain code, not the agent. A user's own
sub-budget (D9) counts too, with the same 5-minute rule: his pods stop when HE has less than
5 minutes of them left, even if the team has plenty.

Every action is written to the audit log with no actor (system) or, for a revocation, the
person who revoked. Nothing here commits: the sync job (or the revoke endpoint) does.
A provider that is down is skipped and retried on the next sync.

Notifications: one per team per threshold per month. A top-up or correction re-arms them,
so a team that is topped up and runs out again is told again. When the team's own budget
stops pods before 100%, the team is told then, in the same sync ("less than 5 minutes left").
A student stopped by his own sub-budget is not announced to the team: his pod says why.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_
from sqlmodel import Session, select

from app.access.credentials import CredentialRevoked, on_credential_revoked
from app.adapters import AdapterError, ProviderAdapter, ResourceNotFound, get_adapter
from app.budget.grants import GrantUse, grant_use
from app.budget.ledger import (
    FUNDING,
    ZERO,
    BudgetStatus,
    Totals,
    available_to_user,
    budget_status,
    key_limit,
    key_share,
    team_totals,
    user_totals,
)
from app.core.audit import write_audit
from app.core.crypto import decrypt
from app.models import (
    AuditLog,
    BudgetPolicy,
    CredentialGrant,
    CredentialStatus,
    GrantStatus,
    Group,
    IssuedResource,
    LedgerEntry,
    Notification,
    OwnerType,
    Provider,
    ProviderCredential,
    ResourceStatus,
    ScopeType,
    UsageSnapshot,
)

if TYPE_CHECKING:
    from app.core.auth import CurrentUser

log = logging.getLogger(__name__)

# What the watchdog can still act on. Stopped pods are already cut off (only storage runs),
# disabled keys and terminated pods are done.
ACTIONABLE = (ResourceStatus.active, ResourceStatus.capped, ResourceStatus.running)

WARN_ACTION = "budget.warn"  # 80%
# Pods stop once less than this much of them is left: one sync cycle (D4: every 5 minutes).
STOP_MARGIN_HOURS = Decimal(5) / Decimal(60)
STOP_REASON = "{whose} budget: less than 5 minutes left"
GRANT_STOP_REASON = "grant ceiling: less than 5 minutes left"
EXHAUSTED_ACTION = "budget.exhausted"  # 100%
GRANT_WARN_ACTION = "grant.warn"  # 80% of a grant ceiling
GRANT_EXHAUSTED_ACTION = "grant.exhausted"  # 100% (or pods stopped by it)


@dataclass
class WatchdogResult:
    warnings: int = 0  # notifications sent (80%, 100%, and pods stopped before 100%)
    pods_stopped: int = 0
    keys_capped: int = 0
    keys_reopened: int = 0
    limits_set: int = 0  # other limit changes
    cut_off: int = 0  # keys and pods under a revoked credential or grant
    errors: list[str] = field(default_factory=list)


# ====================================================================== small helpers
def last_snapshot(session: Session, resource_id: uuid.UUID) -> UsageSnapshot | None:
    return session.exec(
        select(UsageSnapshot)
        .where(UsageSnapshot.issued_resource_id == resource_id)
        .order_by(UsageSnapshot.polled_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).first()


def pod_hourly(res: IssuedResource) -> Decimal:
    """A running pod's cost per hour: GPU + running storage (the prices stored at launch)."""
    d = res.details or {}
    return sum((Decimal(str(d.get(k) or 0)) for k in ("cost_per_hr", "running_storage_per_hr")), ZERO)


def runs_out_within_margin(remaining: Decimal, pods: list[IssuedResource]) -> bool:
    """True when `remaining` won't pay for STOP_MARGIN_HOURS of these running pods (or
    nothing is left at all): the next sync would come too late."""
    return remaining <= ZERO or remaining < sum((pod_hourly(p) for p in pods), ZERO) * STOP_MARGIN_HOURS


def period_start(period: str) -> datetime:
    return datetime(int(period[:4]), int(period[5:7]), 1, tzinfo=timezone.utc)


def _set_details(res: IssuedResource, **changes: Any) -> None:
    """details is JSONB: assign a new dict so SQLAlchemy sees the change. None removes a key."""
    d = dict(res.details or {})
    for k, v in changes.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    res.details = d


def _usd(x: Decimal) -> str:
    return f"${x:,.2f}"


class Lookup:
    """Per-run caches: one adapter per credential, and whether a credential is cut off."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self._adapters: dict[uuid.UUID, ProviderAdapter | None] = {}
        self._professor_of: dict[uuid.UUID, uuid.UUID | None] = {}
        self._reasons: dict[tuple[uuid.UUID, uuid.UUID | None], str | None] = {}
        self._grants: dict[tuple[uuid.UUID, uuid.UUID | None], GrantUse | None] = {}

    def adapter(self, credential_id: uuid.UUID) -> ProviderAdapter | None:
        """The adapter for the credential a resource was issued under, EVEN IF it was revoked:
        cutting off a revoked credential's keys and pods still needs its secret."""
        if credential_id not in self._adapters:
            cred = self.session.get(ProviderCredential, credential_id)
            self._adapters[credential_id] = (
                None if cred is None else get_adapter(cred.provider, decrypt(cred.secret_encrypted))
            )
        return self._adapters[credential_id]

    def professor_of(self, group_id: uuid.UUID) -> uuid.UUID | None:
        if group_id not in self._professor_of:
            group = self.session.get(Group, group_id)
            self._professor_of[group_id] = group.professor_id if group else None
        return self._professor_of[group_id]

    def cut_off_reason(self, res: IssuedResource) -> str | None:
        """'credential.revoke' or 'grant.revoke' if the money behind this resource is gone."""
        professor_id = self.professor_of(res.group_id)
        key = (res.credential_id, professor_id)
        if key not in self._reasons:
            self._reasons[key] = self._reason(res.credential_id, professor_id)
        return self._reasons[key]

    def grant_key(self, res: IssuedResource) -> tuple[uuid.UUID, uuid.UUID | None]:
        return (res.credential_id, self.professor_of(res.group_id))

    def grant(self, res: IssuedResource, period: str, entries: list[LedgerEntry]) -> GrantUse | None:
        """This month's use of the grant ceiling behind this resource; None = no grant limit."""
        key = self.grant_key(res)
        if key not in self._grants:
            cred_id, professor_id = key
            self._grants[key] = None if professor_id is None else grant_use(
                self.session, cred_id, professor_id, period, entries)
        return self._grants[key]

    def _reason(self, credential_id: uuid.UUID, professor_id: uuid.UUID | None) -> str | None:
        cred = self.session.get(ProviderCredential, credential_id)
        if cred is None or cred.status != CredentialStatus.active:
            return "credential.revoke"
        if cred.owner_type == OwnerType.department:
            grant = self.session.exec(
                select(CredentialGrant.id).where(
                    CredentialGrant.credential_id == credential_id,
                    CredentialGrant.professor_id == professor_id,
                    CredentialGrant.status == GrantStatus.active,
                )
            ).first()
            if grant is None:
                return "grant.revoke"
        return None


# ====================================================================== acting on one resource
def stop_pod(
    session: Session, res: IssuedResource, adapter: ProviderAdapter, *, by: str, reason: str,
    actor: CurrentUser | None = None,
) -> None:
    """Stop a running pod (volume kept, D3) and record it. Raises AdapterError if RunPod
    can't be reached or refuses; nothing is changed then.

    details["stopped_by"] is shown in the dashboards and the API only allows owner,
    professor or watchdog, so a revocation leaves it empty; the audit entry says why."""
    adapter.stop(res.external_ref)
    res.status = ResourceStatus.stopped
    _set_details(res, ready=None, stopped_by=by if by == "watchdog" else None)
    session.add(res)
    write_audit(
        session, actor, "pod.stop", "issued_resource", res.id,
        {"group_id": res.group_id, "user_id": res.user_id, "by": by, "reason": reason},
    )


def cut_off(
    session: Session, res: IssuedResource, adapter: ProviderAdapter, *, reason: str,
    actor: CurrentUser | None = None,
) -> None:
    """Disable a key or stop a pod whose credential or grant was revoked. Something the
    provider no longer knows is recorded as unusable too (disabled key, terminated pod).
    Raises AdapterError if the provider is down; the next sync tries again."""
    details = {"group_id": res.group_id, "user_id": res.user_id, "by": "revocation", "reason": reason}
    if res.provider is Provider.openrouter:
        try:
            adapter.stop(res.external_ref)  # OpenRouter: disable the key
        except ResourceNotFound:
            details["already_gone"] = True
        res.status = ResourceStatus.disabled
        session.add(res)
        write_audit(session, actor, "key.disable", "issued_resource", res.id, details)
        return

    if res.status != ResourceStatus.running:
        return
    try:
        stop_pod(session, res, adapter, by="revocation", reason=reason, actor=actor)
    except ResourceNotFound:
        res.status = ResourceStatus.terminated
        _set_details(res, ready=None)
        session.add(res)
        write_audit(session, actor, "pod.gone", "issued_resource", res.id, {**details, "during": "revocation"})


def apply_key_limit(
    session: Session, res: IssuedResource, adapter: ProviderAdapter, usage: Decimal, available: Decimal,
    result: WatchdogResult,
) -> None:
    """limit = usage + what is left. Nothing left: the key is capped. Money back after a
    top-up: the key re-opens. Only calls OpenRouter when something changes."""
    limit = key_limit(usage, available)
    new_status = ResourceStatus.capped if available <= ZERO else ResourceStatus.active
    if limit == res.current_limit and new_status == res.status:
        return
    adapter.set_limit(res.external_ref, limit)

    if new_status is ResourceStatus.capped and res.status is not ResourceStatus.capped:
        action = "key.cap"
        result.keys_capped += 1
    elif new_status is ResourceStatus.active and res.status is ResourceStatus.capped:
        action = "key.reopen"
        result.keys_reopened += 1
    else:
        action = "key.set_limit"
        result.limits_set += 1
    write_audit(
        session, None, action, "issued_resource", res.id,
        {"group_id": res.group_id, "user_id": res.user_id, "by": "watchdog",
         "from": res.current_limit, "to": limit, "usage": usage, "available": available},
    )
    res.current_limit = limit
    res.status = new_status
    session.add(res)


# ====================================================================== notifications
def _alert(session: Session, group: Group, team: Totals, status: BudgetStatus, period: str,
           group_entries: list[LedgerEntry], result: WatchdogResult) -> None:
    """One notification per threshold per month, re-armed by any new money for the team."""
    if status is BudgetStatus.ok:
        return
    if team.funded <= ZERO and team.spent <= ZERO:
        return  # a team that never got a budget and spends nothing: nothing to say

    exhausted = status is BudgetStatus.exhausted
    action = EXHAUSTED_ACTION if exhausted else WARN_ACTION
    since = max(
        [period_start(period)]
        + [e.created_at for e in group_entries if e.scope_type == ScopeType.group and e.type in FUNDING]
    )
    already = session.exec(
        select(AuditLog.id).where(
            AuditLog.action == action,
            AuditLog.target_type == "group",
            AuditLog.target_id == str(group.id),
            AuditLog.at >= since,
        )
    ).first()
    if already is not None:
        return

    pct = int(team.used_fraction * 100)
    if exhausted:
        message = (
            f"{group.name} has used all of this month's {_usd(team.funded)} budget "
            f"({_usd(team.spent)} spent). API keys are capped and pods stay stopped (they stop "
            "when less than 5 minutes of budget is left) until next month or a top-up from your professor."
        )
    else:
        message = (
            f"{group.name} has used {pct}% of this month's {_usd(team.funded)} budget "
            f"({_usd(team.spent)} spent, {_usd(team.remaining)} left)."
        )
    session.add(Notification(group_id=group.id, message=message, level="critical" if exhausted else "warning"))
    write_audit(
        session, None, action, "group", group.id,
        {"period": period, "funded": team.funded, "spent": team.spent, "percent": pct},
    )
    result.warnings += 1


def _pods_stopped_notice(session: Session, group: Group, team: Totals, stopped: int, result: WatchdogResult) -> None:
    """The team's budget stopped pods before 100%: tell the team now. At 100% the
    "used all" alert says it already, so nothing is added then."""
    if stopped == 0 or budget_status(team) is BudgetStatus.exhausted:
        return
    pods = "1 running pod was" if stopped == 1 else f"{stopped} running pods were"
    session.add(Notification(
        group_id=group.id, level="critical",
        message=(
            f"{group.name} has less than 5 minutes of budget left ({_usd(max(team.remaining, ZERO))} "
            f"of {_usd(team.funded)}), so {pods} stopped before the budget ran out. Files on their "
            "volumes are kept; a top-up from your professor lets you start them again."
        ),
    ))
    result.warnings += 1


# ====================================================================== the two passes the sync runs
def sweep_revoked(session: Session, lookup: Lookup, result: WatchdogResult) -> None:
    """Cut off whatever is still live under a revoked credential or grant (the revoke hook
    may have found the provider down)."""
    live = session.exec(select(IssuedResource).where(IssuedResource.status.in_(ACTIONABLE))).all()  # type: ignore[attr-defined]
    for res in live:
        reason = lookup.cut_off_reason(res)
        adapter = lookup.adapter(res.credential_id)
        if reason is None or adapter is None:
            continue
        if res.provider is Provider.runpod and res.status != ResourceStatus.running:
            continue
        try:
            cut_off(session, res, adapter, reason=reason)
            result.cut_off += 1
        except AdapterError as e:
            result.errors.append(f"cut off {res.id}: {type(e).__name__}")


def enforce_budgets(session: Session, period: str, lookup: Lookup, result: WatchdogResult) -> None:
    """Warn at 80%, stop pods with less than 5 minutes of them left, cap keys at 100%, and
    keep every live key's limit in step. The same for each grant ceiling (budget/grants.py)."""
    entries = list(session.exec(select(LedgerEntry).where(LedgerEntry.period == period)).all())
    by_group: dict[uuid.UUID, list[LedgerEntry]] = defaultdict(list)
    for e in entries:
        if e.group_id is not None:
            by_group[e.group_id].append(e)

    with_user_budget = {
        (p.scope_id, p.group_id)
        for p in session.exec(select(BudgetPolicy).where(BudgetPolicy.scope_type == ScopeType.user)).all()
    }
    resources: dict[uuid.UUID, list[IssuedResource]] = defaultdict(list)
    live = session.exec(select(IssuedResource).where(IssuedResource.status.in_(ACTIONABLE))).all()  # type: ignore[attr-defined]
    for res in live:
        resources[res.group_id].append(res)

    # A grant ceiling spans all of the professor's teams on that account: count its live keys
    # and running pods across them, before going team by team.
    grant_keys: dict[tuple, int] = defaultdict(int)
    grant_pods: dict[tuple, list[IssuedResource]] = defaultdict(list)
    for res in live:
        if lookup.cut_off_reason(res) is not None or lookup.grant(res, period, entries) is None:
            continue
        if res.provider is Provider.openrouter:
            grant_keys[lookup.grant_key(res)] += 1
        elif res.status == ResourceStatus.running:
            grant_pods[lookup.grant_key(res)].append(res)
    stopped_by_grant: dict[tuple, set[uuid.UUID]] = defaultdict(set)  # grant -> teams whose pods it stopped

    for group in session.exec(select(Group).where(Group.archived_at.is_(None))).all():  # type: ignore[union-attr]
        rows = by_group[group.id]
        team = team_totals(rows, group.id, period)
        _alert(session, group, team, budget_status(team), period, rows, result)

        live_keys = sum(
            1 for r in resources[group.id]
            if r.provider is Provider.openrouter and lookup.cut_off_reason(r) is None
        )
        share = key_share(team, live_keys)  # None below 80%
        running_pods = [
            r for r in resources[group.id]
            if r.provider is Provider.runpod and r.status == ResourceStatus.running and lookup.cut_off_reason(r) is None
        ]
        team_low = runs_out_within_margin(team.remaining, running_pods)
        stopped_by_team = 0
        for res in resources[group.id]:
            if lookup.cut_off_reason(res) is not None:
                continue  # sweep_revoked's job
            adapter = lookup.adapter(res.credential_id)
            if adapter is None:
                continue
            user = user_totals(rows, res.user_id, group.id, period) if (res.user_id, group.id) in with_user_budget else None
            available = available_to_user(team, user)
            if share is not None and res.provider is Provider.openrouter:
                available = min(available, share)
            grant = lookup.grant(res, period, entries)
            if grant is not None and res.provider is Provider.openrouter:
                available = min(available, max(ZERO, grant.left))
                grant_share = key_share(grant.totals, grant_keys[lookup.grant_key(res)])
                if grant_share is not None:
                    available = min(available, grant_share)
            try:
                if res.provider is Provider.openrouter:
                    snap = last_snapshot(session, res.id)
                    apply_key_limit(session, res, adapter, snap.cumulative_usd if snap else ZERO, available, result)
                elif res.status == ResourceStatus.running:
                    # The team's margin counts all its running pods; a user's own budget only his;
                    # a grant ceiling every running pod of the professor on that account.
                    user_low = user is not None and runs_out_within_margin(
                        user.remaining, [p for p in running_pods if p.user_id == res.user_id])
                    grant_low = grant is not None and runs_out_within_margin(
                        grant.left, grant_pods[lookup.grant_key(res)])
                    if team_low or user_low or grant_low:
                        reason = (STOP_REASON.format(whose="team" if team_low else "user")
                                  if team_low or user_low else GRANT_STOP_REASON)
                        stop_pod(session, res, adapter, by="watchdog", reason=reason)
                        result.pods_stopped += 1
                        stopped_by_team += team_low
                        if not (team_low or user_low):
                            stopped_by_grant[lookup.grant_key(res)].add(group.id)
            except AdapterError as e:
                result.errors.append(f"enforce {res.id}: {type(e).__name__}")
                log.warning("watchdog: could not act on %s (%s)", res.id, type(e).__name__)
        _pods_stopped_notice(session, group, team, stopped_by_team, result)

    _grant_alerts(session, period, entries, stopped_by_grant, result)


def _grant_alerts(session: Session, period: str, entries: list[LedgerEntry],
                  stopped_by_grant: dict[tuple, set[uuid.UUID]], result: WatchdogResult) -> None:
    """Once a month per grant: "grant.warn" at 80% for the department, "grant.exhausted" at 100%
    (or once it stopped pods) for the department and the professor's teams that use the account.
    A new or changed ceiling re-arms both. Every active grant with a ceiling is checked, even one
    whose pods are all stopped already."""
    grants = session.exec(
        select(CredentialGrant).where(
            CredentialGrant.status == GrantStatus.active,
            CredentialGrant.ceiling_usd.is_not(None),  # type: ignore[union-attr]
        )
    ).all()
    for g in grants:
        key = (g.credential_id, g.professor_id)
        use = grant_use(session, g.credential_id, g.professor_id, period, entries)
        if use is None:
            continue
        exhausted = use.left <= ZERO or bool(stopped_by_grant.get(key))
        warning = use.ceiling > ZERO and use.spent >= use.ceiling * Decimal("0.8")
        if not (exhausted or warning):
            continue
        action = GRANT_EXHAUSTED_ACTION if exhausted else GRANT_WARN_ACTION
        changed = session.exec(
            select(AuditLog.at).where(or_(
                (AuditLog.action == "credential.grant")
                & (AuditLog.details["grant_id"].astext == str(use.grant_id)),  # type: ignore[index]
                (AuditLog.action == "grant.update") & (AuditLog.target_id == str(use.grant_id)),
            )).order_by(AuditLog.at.desc())  # type: ignore[attr-defined]
        ).first()
        since = max([period_start(period)] + ([changed] if changed else []))
        already = session.exec(
            select(AuditLog.id).where(
                AuditLog.action == action, AuditLog.target_type == "credential_grant",
                AuditLog.target_id == str(use.grant_id), AuditLog.at >= since,
            )
        ).first()
        if already is not None:
            continue
        credential_id, professor_id = key
        cred = session.get(ProviderCredential, credential_id)
        write_audit(
            session, None, action, "credential_grant", use.grant_id,
            {"credential_id": credential_id, "professor_id": professor_id, "period": period,
             "ceiling": use.ceiling, "spent": use.spent, "account": cred.label if cred else None},
        )
        if not exhausted:
            continue
        account = cred.label if cred else "the department account"
        teams = session.exec(
            select(IssuedResource.group_id).join(Group, Group.id == IssuedResource.group_id).where(
                Group.professor_id == professor_id, Group.archived_at.is_(None),  # type: ignore[union-attr]
                IssuedResource.credential_id == credential_id,
                IssuedResource.status.in_((*ACTIONABLE, ResourceStatus.stopped)),  # type: ignore[attr-defined]
            )
        ).all()
        for group_id in sorted(set(teams)):
            session.add(Notification(
                group_id=group_id, level="critical",
                message=(
                    f"Your professor's monthly limit of {_usd(use.ceiling)} on {account} is used up "
                    f"({_usd(use.spent)} spent). Keys and pods on that account are capped or stopped until "
                    "next month, or until the department raises the limit. Files on stopped pods are kept."
                ),
            ))
            result.warnings += 1


# ====================================================================== the revoke hook
@on_credential_revoked
def cut_off_on_revoke(session: Session, actor: CurrentUser | None, event: CredentialRevoked) -> None:
    """Revoking a credential (or one professor's grant) cuts off its keys and pods at once,
    in the revoke request's own transaction. A provider that is down is left for the sync."""
    q = select(IssuedResource).where(
        IssuedResource.credential_id == event.credential_id,
        IssuedResource.status.in_(ACTIONABLE),  # type: ignore[attr-defined]
    )
    if event.professor_id is not None:
        q = q.join(Group, Group.id == IssuedResource.group_id).where(Group.professor_id == event.professor_id)
    lookup = Lookup(session)
    for res in session.exec(q).all():
        adapter = lookup.adapter(res.credential_id)
        if adapter is None:
            continue
        try:
            cut_off(session, res, adapter, reason=event.action, actor=actor)
        except AdapterError as e:
            log.warning("revoke: could not cut off %s now (%s); the next sync will", res.id, type(e).__name__)
