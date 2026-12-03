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
     24 hours, and the department decides).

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
    LedgerEntry,
    OwnerType,
    ProfessorProviderBinding,
    ProviderCredential,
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


def _budgets_on(session: Session, credential_ids: list[uuid.UUID], period: str) -> Decimal:
    """What is left of the budgets of every team whose professor uses one of these accounts."""
    professors = session.exec(
        select(ProfessorProviderBinding.professor_id).where(
            ProfessorProviderBinding.credential_id.in_(credential_ids)  # type: ignore[attr-defined]
        )
    ).all()
    if not professors:
        return ZERO
    groups = session.exec(select(Group.id).where(Group.professor_id.in_(set(professors)))).all()  # type: ignore[attr-defined]
    rows = session.exec(select(LedgerEntry).where(LedgerEntry.period == period)).all()
    return sum((max(ZERO, team_totals(rows, g, period).remaining) for g in groups), ZERO)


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


def _warn_if_budgets_exceed_money(session: Session, department_id: uuid.UUID,
                                  creds: list[ProviderCredential], period: str) -> bool:
    ids = [c.id for c in creds]
    stored = latest_balances(session, ids)
    if len(stored) < len(ids):
        return False  # an account has never answered: nothing to compare yet
    if any(not s.prepaid for s in stored.values()):
        return False  # an invoiced account cannot run dry
    money = sum((s.balance_usd for s in stored.values()), ZERO)
    budgets = _budgets_on(session, ids, period)
    if budgets <= money:
        return False

    per_account = ", ".join(f"{c.label} {_usd(stored[c.id].balance_usd)}" for c in creds)
    reason = (
        f"ISSUE: The budgets still unspent by the teams ({_usd(budgets)}) are bigger than the money on the department's provider accounts ({_usd(money)}).\n"
        f"EVIDENCE: Balances: {per_account}. Budgets count what each team has left this month.\n"
        "PROPOSED ACTION: Add credit to the accounts, or lower team budgets, before the accounts run dry.\n"
        "IF IGNORED: A team can be under its budget and still lose its keys and pods when an account has no money left."
    )
    _, created = escalation_service(session).create(
        kind="escalate_to_department", target=f"account-balance:{department_id}", reason=reason,
        professor_id=None, department_id=str(department_id),
    )
    return created
