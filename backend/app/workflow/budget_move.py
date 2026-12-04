"""The budget-move rule: when a team will run out, which of the professor's other teams gives
money, and how much. Plain code, no LLM.

Steps (the same every time on the same data):
 1. A team is SHORT when its forecast spend for the month is above its budget.
    shortfall = forecast - budget.
 2. A possible giver is another team of the SAME professor that will not run out itself.
    spare = budget - forecast - a safety margin of 10% of its budget. A forecast can be wrong,
    so a team never gives away the last of its money.
 3. The giver is the one with the most money left. A tie goes to the lower name, so the
    answer never changes between runs.
 4. amount = the smallest of: the shortfall, the giver's spare money, the giver's money left.
    Amounts under MIN_MOVE_USD are not worth a proposal, so there is no move.
 5. The team with the biggest shortfall is served first. If nobody can give to it, the next
    team in line is tried. One move comes back, or None.

The result is only a proposal. A professor approves it (see insight/executors.py).
Numbers come from the same forecast the agent uses (agent/tools/forecast.py).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal

from sqlmodel import Session, select

from app.agent.tools.forecast import tool_forecast_spend
from app.models import Group

CENT = Decimal("0.01")
SAFETY_MARGIN = Decimal("0.10")  # a giver keeps this share of its budget on top of its forecast
MIN_MOVE_USD = Decimal("1.00")


def _usd(value) -> Decimal:
    """Money from the forecast's rounded floats, exact to the cent."""
    return Decimal(str(round(float(value), 2)))


@dataclass(frozen=True)
class TeamPosition:
    team_id: str
    name: str
    balance_usd: Decimal  # money the team has this month (allocation + rollover + top-ups)
    spent_usd: Decimal
    projected_total_usd: Decimal  # forecast of this month's total spend

    @property
    def remaining_usd(self) -> Decimal:
        return max(self.balance_usd - self.spent_usd, Decimal(0))

    @property
    def shortfall_usd(self) -> Decimal:
        """How far over its budget the forecast goes (0 if it will not run out)."""
        return max(self.projected_total_usd - self.balance_usd, Decimal(0))

    @property
    def spare_usd(self) -> Decimal:
        """Money the team can give: what it will not need this month, minus the safety margin."""
        return max(self.balance_usd - self.projected_total_usd - self.balance_usd * SAFETY_MARGIN, Decimal(0))


@dataclass(frozen=True)
class BudgetMove:
    from_team_id: str
    to_team_id: str
    amount_usd: Decimal
    covers_shortfall: bool  # False when the giver can only cover part of what is missing

    def payload(self) -> dict:
        """The payload of a propose_budget_change escalation."""
        return {"from_team_id": self.from_team_id, "to_team_id": self.to_team_id,
                "amount_usd": str(self.amount_usd)}


def choose_budget_move(teams: list[TeamPosition]) -> BudgetMove | None:
    """The one move to propose for these teams (all of one professor), or None."""
    short = sorted((t for t in teams if t.shortfall_usd > 0), key=lambda t: (-t.shortfall_usd, t.name))
    for receiver in short:
        givers = sorted(
            (t for t in teams if t.team_id != receiver.team_id and t.spare_usd > 0 and t.remaining_usd > 0),
            key=lambda t: (-t.remaining_usd, t.name),
        )
        if not givers:
            continue
        giver = givers[0]
        amount = min(receiver.shortfall_usd, giver.spare_usd, giver.remaining_usd).quantize(CENT, ROUND_DOWN)
        if amount < MIN_MOVE_USD:
            continue
        return BudgetMove(giver.team_id, receiver.team_id, amount, amount >= receiver.shortfall_usd)
    return None


def team_positions(session: Session, professor_id: uuid.UUID, now: datetime | None = None) -> list[TeamPosition]:
    """Where each of the professor's teams stands this month, from the real ledger."""
    now = now or datetime.now(timezone.utc)
    out = []
    for g in session.exec(
        select(Group).where(Group.professor_id == professor_id, Group.archived_at.is_(None))  # type: ignore[union-attr]
    ).all():
        f = tool_forecast_spend(session, str(g.id), now=now)
        if f.get("status") != "ok":
            continue
        out.append(TeamPosition(str(g.id), g.name, _usd(f["balance_usd"]), _usd(f["spent_usd"]),
                                _usd(f["projected_total_usd"])))
    return out


def budget_move_for(session: Session, professor_id: uuid.UUID, now: datetime | None = None) -> BudgetMove | None:
    """The move to propose for one professor's teams right now, or None."""
    return choose_budget_move(team_positions(session, professor_id, now))
