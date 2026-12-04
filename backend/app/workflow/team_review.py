"""The team review as a workflow (Person 2, task 1): the same steps every time.

    1. READ     the six checks, always all of them: budget, forecast, spend per key and pod,
                idle pods, spend jumps, and the budget-move rule (budget_move.py).
    2. DECIDE   rules in code (decide_team), a team can get more than one action:
                  idle pod                         -> propose stopping that pod
                  key whose spend jumped           -> propose disabling that key
                  still short after those          -> warn the team, and also propose a budget move
                                                      when a sibling team has spare money
                  healthy                          -> nothing
    3. WRITE    the text of each action (templates.py now; the LLM in task 4)
    4. ACT      the same tools the agent uses (warn_user, propose_*), so the 24-hour cooldown,
                the checks inside the tools and the professor's approval all stay as they are.

If a read fails, nothing is decided: a review that could not look never acts.
The agent code is not touched; app/jobs/agent.py still runs it until task 5.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from sqlmodel import Session

from app.jobs.sync_health import stale_sync_problem
from app.models import Group
from app.workflow import templates
from app.workflow.budget_move import BudgetMove, TeamPosition, choose_budget_move, team_positions

LIVE_KEY_STATUS = ("active", "capped")


# ------------------------------------------------------------------------------ 1. READ
@dataclass(frozen=True)
class TeamFacts:
    team_id: str
    team_name: str
    budget: dict = field(default_factory=dict)  # get_budgets
    forecast: dict = field(default_factory=dict)  # forecast_spend
    usage: dict = field(default_factory=dict)  # get_usage
    idle_pods: list = field(default_factory=list)  # list_idle_pods
    anomalies: list = field(default_factory=list)  # detect_spend_anomalies
    move: BudgetMove | None = None  # the budget-move rule, only when THIS team is the receiver
    positions: dict = field(default_factory=dict)  # team_id -> TeamPosition, for the names in the text
    problems: list = field(default_factory=list)  # reads that failed: if any, nothing is decided

    def usage_row(self, resource_id: str) -> dict | None:
        return next((r for r in self.usage.get("resources", []) if r["id"] == resource_id), None)


def gather_team_facts(session: Session, team_id: uuid.UUID, now: datetime | None = None) -> TeamFacts:
    # The tools are imported here, not at the top, so the evaluation can use the rules below
    # without loading the database tools (it reads a simulated server instead).
    from app.agent.tools.anomalies import tool_detect_spend_anomalies
    from app.agent.tools.budgets import tool_get_budgets
    from app.agent.tools.forecast import tool_forecast_spend
    from app.agent.tools.idle_pods import tool_list_idle_pods
    from app.agent.tools.usage import tool_get_usage

    now = now or datetime.now(timezone.utc)
    group = session.get(Group, team_id)
    if group is None:
        return TeamFacts(str(team_id), "", problems=[f"unknown team: {team_id}"])
    tid = str(team_id)
    reads = {
        "budget": tool_get_budgets(session, tid, now=now),
        "forecast": tool_forecast_spend(session, tid, now=now),
        "usage": tool_get_usage(session, tid, now=now),
        "idle_pods": tool_list_idle_pods(session, tid, now=now),
        "anomalies": tool_detect_spend_anomalies(session, tid, now=now),
    }
    problems = [f"{name}: {r.get('detail', 'failed')}" for name, r in reads.items() if r.get("status") != "ok"]
    stale = stale_sync_problem(session, now)  # old numbers must not lead to a warning or a proposal
    if stale:
        problems.append(stale)

    positions = {p.team_id: p for p in team_positions(session, group.professor_id, now)}
    move = choose_budget_move(list(positions.values()))
    if move is not None and move.to_team_id != tid:
        move = None  # a move for a sibling team is that team's review to propose

    return TeamFacts(
        team_id=tid, team_name=group.name,
        budget=reads["budget"], forecast=reads["forecast"], usage=reads["usage"],
        idle_pods=reads["idle_pods"].get("idle_pods", []), anomalies=reads["anomalies"].get("anomalies", []),
        move=move, positions=positions, problems=problems,
    )


# ------------------------------------------------------------------------------ 2. DECIDE
@dataclass(frozen=True)
class Action:
    kind: str  # warn_user | propose_pod_stop | propose_key_disable | propose_budget_change
    target: str  # the pod, key or team the action is about
    facts: dict  # everything the text needs; the text may not add numbers of its own
    amount_usd: str | None = None  # budget moves only


RECENT_DAYS = 3  # the short window that catches spending that has just sped up


def effective_forecast(forecast: dict) -> dict:
    """The forecast to decide on. The 7-day rate reacts slowly when spending suddenly rises (a new
    pod two days ago is diluted by five quiet days), so when the last 3 days run faster, project
    from that rate instead. It only ever raises the forecast: it can add a warning, never remove one."""
    days_elapsed, days_left = forecast.get("days_elapsed", 0), forecast.get("days_left", 0)
    if days_elapsed < RECENT_DAYS or "last_3_days_usd" not in forecast:
        return forecast
    rate = round(forecast["last_3_days_usd"] / RECENT_DAYS, 2)
    spent, balance = forecast["spent_usd"], forecast["balance_usd"]
    projected = round(spent + rate * days_left, 2)
    if projected <= forecast.get("projected_total_usd", 0):
        return forecast
    runout = None
    if spent >= balance:
        runout = 0.0
    elif projected > balance and rate > 0:
        runout = round((balance - spent) / rate, 1)
    return {**forecast, "daily_rate_usd": rate, "rate_window_days": RECENT_DAYS,
            "projected_total_usd": projected, "will_exceed": projected > balance,
            "days_until_runout": runout}


def decide_team(facts: TeamFacts) -> list[Action]:
    """The rules. Pure: the same facts always give the same actions."""
    if facts.problems or not facts.forecast:
        return []
    forecast = effective_forecast(facts.forecast)
    base = {"team_name": facts.team_name, "forecast": forecast}
    days_left = forecast.get("days_left", 0)
    actions: list[Action] = []
    saving = 0.0  # what stopping the faulty things would save before the month ends

    for pod in facts.idle_pods:
        actions.append(Action("propose_pod_stop", pod["id"], {**base, "pod": pod}))
        saving += (pod.get("hourly_usd") or 0.0) * 24 * days_left

    for a in facts.anomalies:
        row = facts.usage_row(a["resource_id"])
        if row is None or row["type"] != "key" or row["status"] not in LIVE_KEY_STATUS:
            continue  # only a live key can be disabled; a pod's jump is the idle-pod check's job
        actions.append(Action("propose_key_disable", row["id"], {**base, "anomaly": a, "key": row}))
        saving += row["last_7_days_usd"] / 7 * days_left

    # No spend at all in the last 3 days: the burst that drove the 7-day rate has ended.
    stopped_spending = (forecast.get("days_elapsed", 0) >= 3
                        and forecast.get("last_3_days_usd", 1.0) <= 0.005)

    if forecast.get("will_exceed") and not stopped_spending:
        shortfall = forecast["projected_total_usd"] - forecast["balance_usd"]
        if shortfall - saving > 0.005:  # the faulty things do not fix it on their own
            warn = {**base, "top_drivers": facts.usage.get("top_drivers", []), "window_days": 7}  # get_usage looks back 7 days
            if facts.move is not None:
                giver = facts.positions[facts.move.from_team_id]
                move = {"from_team_id": facts.move.from_team_id, "from_name": giver.name,
                        "amount_usd": str(facts.move.amount_usd), "giver_spare_usd": str(giver.spare_usd),
                        "covers_shortfall": facts.move.covers_shortfall}
                actions.append(Action("propose_budget_change", facts.team_id, {**base, "move": move},
                                      amount_usd=str(facts.move.amount_usd)))
            # The team is told either way: a move needs the professor's approval and may be refused.
            actions.append(Action("warn_user", facts.team_id, warn))
    return actions


# ------------------------------------------------------------------------------ 3 + 4. WRITE, ACT
@dataclass(frozen=True)
class ReviewResult:
    team_id: str
    actions: list  # the Actions decided
    results: list  # what each tool answered, in the same order (empty when act=False)
    problems: list  # reads that failed


def review_team(session: Session, team_id: uuid.UUID, now: datetime | None = None, *,
                write: Callable[[str, dict], str] = templates.write, act: bool = True) -> ReviewResult:
    """Run the whole team review once. act=False decides and writes nothing (a dry run)."""
    from app.agent.tools.propose import tool_propose_budget_change, tool_propose_key_disable, tool_propose_pod_stop
    from app.agent.tools.warn import tool_warn_user

    now = now or datetime.now(timezone.utc)
    facts = gather_team_facts(session, team_id, now)
    actions = decide_team(facts)
    results = []
    if act:
        for a in actions:
            text = write(a.kind, a.facts)
            if a.kind == "warn_user":
                r = tool_warn_user(session, a.target, text)
            elif a.kind == "propose_pod_stop":
                r = tool_propose_pod_stop(session, a.target, text)
            elif a.kind == "propose_key_disable":
                r = tool_propose_key_disable(session, a.target, text)
            else:
                r = tool_propose_budget_change(session, a.facts["move"]["from_team_id"], a.target, a.amount_usd, text, now=now)
            results.append({"kind": a.kind, "target": a.target, **r})
    return ReviewResult(facts.team_id, actions, results, facts.problems)