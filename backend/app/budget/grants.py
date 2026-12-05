"""Grant ceilings: the most one professor may spend through one department account each month.

The department lends an account (OpenRouter or RunPod) to a professor with a grant, and can put
a monthly ceiling on it. This is separate from the professor's budget ceiling (D1): a professor
on "tracking only" has no budget ceiling, so the grant ceiling is the only thing that stops him
spending the department's money.

    spent this month   every spend line (and RunPod bill correction) of his teams, deleted ones
                       too, paid through that account in the month
    left               ceiling - spent; None when there is no ceiling (or it is not a department
                       account), meaning "no grant limit"

Enforced in three places, with the same numbers:
  * the watchdog (every sync): his keys on that account are capped at what is left, his pods on
    it stop when less than 5 minutes of them is left (jobs/watchdog.py);
  * the pre-launch check: a pod is refused unless what is left covers 1 hour of it, after
    1 hour of his pods already running on that account (access/pods.py);
  * issuing a key: its limit is never more than what is left (access/keys.py).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from sqlmodel import Session, select

from app.budget.ledger import ZERO, Totals, money
from app.models import (
    CredentialGrant,
    CredentialStatus,
    GrantStatus,
    Group,
    LedgerEntry,
    LedgerType,
    OwnerType,
    ProviderCredential,
)


@dataclass(frozen=True)
class GrantUse:
    grant_id: uuid.UUID
    ceiling: Decimal
    spent: Decimal

    @property
    def left(self) -> Decimal:
        return self.ceiling - self.spent

    @property
    def totals(self) -> Totals:
        """As a budget, so the 80% rules of the team budget (key split) apply unchanged."""
        return Totals(self.ceiling, self.spent)


def professor_group_ids(session: Session, professor_id: uuid.UUID) -> list[uuid.UUID]:
    """Every team of the professor, deleted ones too: their spend this month still happened."""
    return list(session.exec(select(Group.id).where(Group.professor_id == professor_id)).all())


def spent_through(entries: Iterable[LedgerEntry], credential_id: uuid.UUID,
                  group_ids: Iterable[uuid.UUID], period: str) -> Decimal:
    groups = set(group_ids)
    return money(-sum(
        (e.amount for e in entries
         if e.period == period and e.type == LedgerType.spend
         and e.credential_id == credential_id and e.group_id in groups),
        ZERO,
    ))


def active_grant(session: Session, credential_id: uuid.UUID, professor_id: uuid.UUID) -> CredentialGrant | None:
    cred = session.get(ProviderCredential, credential_id)
    if cred is None or cred.owner_type != OwnerType.department or cred.status != CredentialStatus.active:
        return None  # not a department account, or revoked (the revoke cascade handles that)
    return session.exec(
        select(CredentialGrant).where(
            CredentialGrant.credential_id == credential_id,
            CredentialGrant.professor_id == professor_id,
            CredentialGrant.status == GrantStatus.active,
        )
    ).first()


def grant_use(session: Session, credential_id: uuid.UUID, professor_id: uuid.UUID, period: str,
              entries: Iterable[LedgerEntry] | None = None) -> GrantUse | None:
    """This month's use of the professor's grant on this account. None = no grant limit
    (his own account, or a grant without a ceiling). `entries` may be the month's ledger lines
    already loaded; otherwise they are read here."""
    grant = active_grant(session, credential_id, professor_id)
    if grant is None or grant.ceiling_usd is None:
        return None
    groups = professor_group_ids(session, professor_id)
    if entries is None:
        entries = session.exec(
            select(LedgerEntry).where(
                LedgerEntry.period == period,
                LedgerEntry.credential_id == credential_id,
                LedgerEntry.type == LedgerType.spend,
            )
        ).all() if groups else []
    return GrantUse(grant.id, money(grant.ceiling_usd), spent_through(entries, credential_id, groups, period))


def grant_spent_this_month(session: Session, grant: CredentialGrant, period: str) -> Decimal:
    """What the professor spent through the granted account this month (shown next to the ceiling)."""
    groups = professor_group_ids(session, grant.professor_id)
    if not groups:
        return ZERO
    entries = session.exec(
        select(LedgerEntry).where(
            LedgerEntry.period == period,
            LedgerEntry.credential_id == grant.credential_id,
            LedgerEntry.type == LedgerType.spend,
        )
    ).all()
    return spent_through(entries, grant.credential_id, groups, period)
