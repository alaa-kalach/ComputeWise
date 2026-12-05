"""Account balances (Fix 5): is there enough real money behind the budgets?

The department's provider accounts (OpenRouter credits, RunPod balance) hold real money. Team
budgets are only numbers in our ledger. If the budgets handed out are bigger than what the
accounts really hold, a team can be "under budget" and still have its keys and pods stop,
because the account ran dry.

Once an hour per account (the sync runs every 5 minutes, but a provider is asked only when
its last answer is an hour old):

  1. Read the balance of each active DEPARTMENT credential (adapter.fetch_balance). The answer
     is saved as a "balance.check" audit entry, so no migration is needed. A failed call is
     saved too (with its error), so a provider that is down is retried in an hour, not at
     every sync.
  2. Add up what is left of the budgets of the teams that spend through those accounts and
     compare it with the money on them.
  3. Budgets bigger than the money: escalate_to_department (EscalationService: once per
     24 hours, and the department acknowledges it). The evidence lists the teams with the most
     budget left, so the total can be checked on the dashboard. While the warning is still
     waiting, every check rewrites its numbers ("read at ..."), so it never shows stale
     balances; once the accounts cover the budgets again, it closes itself as resolved.

A POSTPAID account is invoiced afterwards and cannot run dry, so a department that has one
is never warned. The department sees every balance in the Credentials section.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlmodel import Session, select

from app.access.credentials import adapter_for_credential
from app.adapters import AdapterError
from app.budget.ledger import ZERO, period_of, team_totals
from app.core.audit import write_audit
from app.insight.wiring import escalation_service
from app.models import (
    AuditLog,
    CredentialStatus,
    Group,
    Escalation,
    LedgerEntry,
    OwnerType,
    Professor,
    ProfessorProviderBinding,
    ProviderCredential,
    User,
)

BALANCE_ACTION = "balance.check"
BALANCE_EVERY = timedelta(hours=1)


@dataclass(frozen=True)
class StoredBalance:
    balance_usd: Decimal
    prepaid: bool
    checked_at: datetime


@dataclass
class BalanceResult:
    checked: int = 0   # accounts whose balance was read
    failed: int = 0    # accounts whose provider did not answer
    warned: int = 0    # departments told that budgets are bigger than the money


def _target(credential_id: uuid.UUID) -> str:
    return f"balance:{credential_id}"


def _time(entry: AuditLog) -> datetime:
    t = datetime.fromisoformat(str(entry.details["checked_at"]))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _entries(session: Session, credential_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[AuditLog]]:
    """Every balance check per credential, newest first."""
    by_target = {_target(c): c for c in credential_ids}
    out: dict[uuid.UUID, list[AuditLog]] = {c: [] for c in credential_ids}
    if not by_target:
        return out
    rows = session.exec(
        select(AuditLog)
        .where(AuditLog.action == BALANCE_ACTION, AuditLog.target_id.in_(list(by_target)))  # type: ignore[attr-defined]
        .order_by(AuditLog.at.desc())  # type: ignore[attr-defined]
    ).all()
    for row in rows:
        out[by_target[row.target_id]].append(row)
    return out


def latest_balances(session: Session, credential_ids: list[uuid.UUID]) -> dict[uuid.UUID, StoredBalance]:
    """The last balance each credential answered with (a failed check is skipped)."""
    out: dict[uuid.UUID, StoredBalance] = {}
    for cid, rows in _entries(session, credential_ids).items():
        for row in rows:
            if "balance_usd" in row.details:
                out[cid] = StoredBalance(Decimal(str(row.details["balance_usd"])), bool(row.details.get("prepaid", True)), _time(row))
                break
    return out


def _usd(x: Decimal) -> str:
    return f"${x:,.2f}"


@dataclass(frozen=True)
class TeamLeft:
    team: str
    professor: str
    left: Decimal


def _teams_on(session: Session, credential_ids: list[uuid.UUID], period: str) -> list[TeamLeft]:
    """What is left of the budget of every team whose professor uses one of these accounts,
    most first. Deleted teams and removed professors are left out: they can't spend."""
    professors = session.exec(
        select(ProfessorProviderBinding.professor_id).where(
            ProfessorProviderBinding.credential_id.in_(credential_ids)  # type: ignore[attr-defined]
        )
    ).all()
    if not professors:
        return []
    rows = session.exec(
        select(Group, User.name)
        .join(Professor, Professor.id == Group.professor_id)
        .join(User, User.id == Professor.user_id)
        .where(
            Group.professor_id.in_(set(professors)),  # type: ignore[attr-defined]
            Group.archived_at.is_(None),  # type: ignore[union-attr]
            Professor.removed_at.is_(None),  # type: ignore[union-attr]
        )
    ).all()
    entries = session.exec(select(LedgerEntry).where(LedgerEntry.period == period)).all()
    teams = [TeamLeft(g.name, name, max(ZERO, team_totals(entries, g.id, period).remaining)) for g, name in rows]
    return sorted((t for t in teams if t.left > ZERO), key=lambda t: (-t.left, t.team))


def _budgets_on(session: Session, credential_ids: list[uuid.UUID], period: str) -> Decimal:
    """What is left of the budgets of every team whose professor uses one of these accounts."""
    return sum((t.left for t in _teams_on(session, credential_ids, period)), ZERO)


def check_account_balances(session: Session, now: datetime) -> BalanceResult:
    """Read the balances that are due, then warn each department whose budgets are too big.
    Adds to the caller's transaction; the sync commits it."""
    result = BalanceResult()
    creds = session.exec(
        select(ProviderCredential).where(
            ProviderCredential.owner_type == OwnerType.department,
            ProviderCredential.status == CredentialStatus.active,
        )
    ).all()
    history = _entries(session, [c.id for c in creds])

    for cred in creds:
        last = history[cred.id][0] if history[cred.id] else None
        if last is not None and now - _time(last) < BALANCE_EVERY:
            continue
        adapter = adapter_for_credential(session, cred.id)
        if adapter is None:
            continue
        details: dict = {"credential_id": str(cred.id), "provider": cred.provider.value, "checked_at": now.isoformat()}
        try:
            got = adapter.fetch_balance()
            details.update(balance_usd=got.balance_usd, prepaid=got.prepaid)
            result.checked += 1
        except AdapterError as e:
            details["error"] = type(e).__name__
            result.failed += 1
        write_audit(session, None, BALANCE_ACTION, "job", _target(cred.id), details)
    session.flush()

    by_department: dict[uuid.UUID, list[ProviderCredential]] = {}
    for cred in creds:
        by_department.setdefault(cred.owner_id, []).append(cred)
    period = period_of(now)
    for department_id, group in by_department.items():
        if _warn_if_budgets_exceed_money(session, department_id, group, period):
            result.warned += 1
    return result


TOP_TEAMS = 5  # teams named in the evidence; the rest are summed


def _target_for(department_id: uuid.UUID) -> str:
    return f"account-balance:{department_id}"


def _pending_warning(session: Session, department_id: uuid.UUID) -> Escalation | None:
    return session.exec(
        select(Escalation).where(
            Escalation.kind == "escalate_to_department",
            Escalation.target == _target_for(department_id),
            Escalation.status == "pending",
        )
    ).first()


def _reason(creds: list[ProviderCredential], stored: dict[uuid.UUID, StoredBalance],
            money: Decimal, teams: list[TeamLeft]) -> str:
    budgets = sum((t.left for t in teams), ZERO)
    read_at = max(s.checked_at for s in stored.values())
    per_account = ", ".join(f"{c.label} {_usd(stored[c.id].balance_usd)}" for c in creds)
    named = ", ".join(f"{t.team} ({t.professor}) {_usd(t.left)}" for t in teams[:TOP_TEAMS])
    rest = teams[TOP_TEAMS:]
    if rest:
        named += f", and {len(rest)} more team{'s' if len(rest) != 1 else ''} {_usd(sum((t.left for t in rest), ZERO))}"
    return (
        f"ISSUE: The budgets still unspent by the teams ({_usd(budgets)}) are bigger than the money on the department's provider accounts ({_usd(money)}).\n"
        f"EVIDENCE: Balances read {read_at:%b} {read_at.day}, {read_at:%H:%M} UTC: {per_account} (Department accounts). "
        f"Budget left this month: {named} (each professor's team cards).\n"
        "PROPOSED ACTION: Add credit to the accounts, or ask the professors to lower team budgets, before the accounts run dry.\n"
        "IF IGNORED: A team can be under its budget and still lose its keys and pods when an account has no money left."
    )


def _warn_if_budgets_exceed_money(session: Session, department_id: uuid.UUID,
                                  creds: list[ProviderCredential], period: str) -> bool:
    ids = [c.id for c in creds]
    stored = latest_balances(session, ids)
    if len(stored) < len(ids):
        return False  # an account has never answered: nothing to compare yet
    if any(not s.prepaid for s in stored.values()):
        return False  # an invoiced account cannot run dry
    money = sum((s.balance_usd for s in stored.values()), ZERO)
    teams = _teams_on(session, ids, period)
    budgets = sum((t.left for t in teams), ZERO)
    pending = _pending_warning(session, department_id)

    if budgets <= money:
        if pending is not None:  # fixed (credit added or budgets lowered): close it, nothing to do
            pending.status, pending.decided_at = "approved", datetime.now(timezone.utc)
            pending.result = {"resolved": True, "money_usd": str(money), "budgets_usd": str(budgets)}
            session.add(pending)
            write_audit(session, None, "escalation.resolve", "escalation", pending.id,
                        {"kind": pending.kind, "target": pending.target})
        return False

    reason = _reason(creds, stored, money, teams)
    if pending is not None:  # still waiting: show today's numbers, not the ones it was raised with
        if pending.reason != reason:
            pending.reason = reason
            session.add(pending)
        return False
    _, created = escalation_service(session).create(
        kind="escalate_to_department", target=_target_for(department_id), reason=reason,
        professor_id=None, department_id=str(department_id),
    )
    return created
