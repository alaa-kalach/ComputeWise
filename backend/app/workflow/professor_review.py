"""The professor review as a workflow (Person 2, task 2): the same four steps as the team review.

    1. READ     get_professor_budget (who pays, ceiling, spend, projected demand) and, for each
                of his teams, get_usage and detect_spend_anomalies.
    2. DECIDE   a professor who pays from his own account: nothing (the department only observes).
                The department pays AND (his demand is over his ceiling OR a team's spend jumped):
                one escalation to the department admin. Otherwise nothing.
    3. WRITE    the four-line reason (templates.py now; the LLM in task 4)
    4. ACT      escalate_to_department, the same tool the agent uses: it creates a pending
                escalation, with the 24-hour cooldown. The department admin decides.

If a read fails, nothing is decided. The agent code is not touched.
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
from app.workflow.team_review import Action


# ------------------------------------------------------------------------------ 1. READ
@dataclass(frozen=True)
class ProfessorFacts:
    professor_id: str
    professor_name: str = ""
    budget: dict = field(default_factory=dict)  # get_professor_budget
    jumps: list = field(default_factory=list)  # one entry per spend jump: team_name, label and the numbers
    problems: list = field(default_factory=list)  # reads that failed: if any, nothing is decided


def gather_professor_facts(session: Session, professor_id: uuid.UUID, now: datetime | None = None) -> ProfessorFacts:
    from app.agent.tools.anomalies import tool_detect_spend_anomalies
    from app.agent.tools.department import tool_get_professor_budget
    from app.agent.tools.usage import tool_get_usage

    now = now or datetime.now(timezone.utc)
    pid = str(professor_id)
    budget = tool_get_professor_budget(session, pid, now=now)
    if budget.get("status") != "ok":
        return ProfessorFacts(pid, problems=[f"budget: {budget.get('detail', 'failed')}"])
    stale = stale_sync_problem(session, now)  # old numbers must not lead to an escalation
    if stale:
        return ProfessorFacts(pid, budget["name"], budget, [], [stale])

    problems, jumps = [], []
    if budget["credential"] == "department":  # for "own" nothing is decided, so nothing more is read
        for team_id in budget["team_ids"]:
            team = session.get(Group, uuid.UUID(team_id))
            found = tool_detect_spend_anomalies(session, team_id, now=now)
            usage = tool_get_usage(session, team_id, now=now)
            for name, r in (("anomalies", found), ("usage", usage)):
                if r.get("status") != "ok":
                    problems.append(f"{team.name} {name}: {r.get('detail', 'failed')}")
            if problems:
                continue
            labels = {row["id"]: row["label"] for row in usage["resources"]}
            for a in found["anomalies"]:
                jumps.append({**a, "team_name": team.name, "label": labels.get(a["resource_id"], "a key or pod")})
    return ProfessorFacts(pid, budget["name"], budget, jumps, problems)


# ------------------------------------------------------------------------------ 2. DECIDE
def decide_professor(facts: ProfessorFacts) -> list[Action]:
    """The rules. Pure: the same facts always give the same actions."""
    b = facts.budget
    if facts.problems or not b or b.get("credential") != "department":
        return []
    if b.get("will_exceed_ceiling") or facts.jumps:
        return [Action("escalate_to_department", facts.professor_id,
                       {"professor_name": facts.professor_name, "budget": b, "jumps": facts.jumps})]
    return []


# ------------------------------------------------------------------------------ 3 + 4. WRITE, ACT
@dataclass(frozen=True)
class ProfessorReviewResult:
    professor_id: str
    actions: list
    results: list
    problems: list


def review_professor(session: Session, professor_id: uuid.UUID, now: datetime | None = None, *,
                     write: Callable[[str, dict], str] = templates.write,
                     act: bool = True) -> ProfessorReviewResult:
    """Run the whole professor review once. act=False decides and writes nothing (a dry run)."""
    from app.agent.tools.department import tool_escalate_to_department

    now = now or datetime.now(timezone.utc)
    facts = gather_professor_facts(session, professor_id, now)
    actions = decide_professor(facts)
    results = []
    if act:
        for a in actions:
            r = tool_escalate_to_department(session, a.target, write(a.kind, a.facts))
            results.append({"kind": a.kind, "target": a.target, **r})
    return ProfessorReviewResult(facts.professor_id, actions, results, facts.problems)
