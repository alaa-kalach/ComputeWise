"""The same workflow, run on a simulated server (task 6: the workflow in the evaluation).

The evaluation (evaluation/run_eval.py) has no database: it gives each system a SimServer with
`server.call(tool_name, **args)`. This file reads those tools into the same facts the real
workflow uses, applies the SAME rules (decide_team, decide_professor, choose_budget_move) and
acts through the same tool names. Only the reading and the acting differ; the rules do not.

    solve(server, scenario)   -> the Actions decided   (same call as app.agent.agent.solve)

No model is called: the text is the template text, so a run is free and gives the same result
every time. How good the LLM's text is is measured separately (task 16).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Callable

from app.workflow import templates
from app.workflow.budget_move import TeamPosition, _usd, choose_budget_move
from app.workflow.professor_review import ProfessorFacts, decide_professor
from app.workflow.team_review import Action, TeamFacts, decide_team


def _read(server, name: str, problems: list, **args) -> dict:
    r = server.call(name, **args)
    if r.get("status") != "ok":
        problems.append(f"{name}: {r.get('detail', 'failed')}")
    return r


SYNC_STALE_AFTER_HOURS = 15 / 60  # the same 15 minutes the real sync check uses


def _stale(*reads: dict) -> str:
    """A read that says its numbers are older than 15 minutes means nothing is decided from them."""
    ages = [r["last_sync_hours_ago"] for r in reads if r.get("last_sync_hours_ago") is not None]
    if ages and max(ages) > SYNC_STALE_AFTER_HOURS:
        return f"sync: the data is {max(ages):g} hours old (limit 15 minutes)"
    return ""


def _usage(usage: dict) -> dict:
    """The simulated usage has no labels and no key status; fill them so the rules and the text work."""
    rows = [{**r, "status": r.get("status", "active"),
             "label": r.get("label") or f"{r.get('user') or 'a'}'s {r['type']} {r['id']}"}
            for r in usage.get("resources", [])]
    labels = {r["id"]: r["label"] for r in rows}
    drivers = [{**d, "label": d.get("label") or labels.get(d["id"], d["id"]),
                "spent_usd": d.get("spent_usd", d["last_7_days_usd"])} for d in usage.get("top_drivers", [])]
    return {**usage, "resources": rows, "top_drivers": drivers}


# ------------------------------------------------------------------------------ read
def team_facts(server, team: dict, siblings: list[dict]) -> TeamFacts:
    problems: list[str] = []
    tid = team["id"]
    budget = _read(server, "get_budgets", problems, team_id=tid)
    forecast = _read(server, "forecast_spend", problems, team_id=tid)
    usage = _usage(_read(server, "get_usage", problems, team_id=tid))
    idle = _read(server, "list_idle_pods", problems, team_id=tid)
    anomalies = _read(server, "detect_spend_anomalies", problems, team_id=tid)
    stale = _stale(budget, forecast, usage, idle, anomalies)
    if stale:
        problems.append(stale)

    positions = {}
    for t in siblings:  # the professor's teams, this one included
        b = server.call("get_budgets", team_id=t["id"])
        f = server.call("forecast_spend", team_id=t["id"])
        if b.get("status") == "ok" and f.get("status") == "ok":
            positions[t["id"]] = TeamPosition(t["id"], t["name"], _usd(b["balance_usd"]), _usd(b["spent_usd"]),
                                              _usd(f["projected_total_usd"]))
    move = choose_budget_move(list(positions.values()))
    if move is not None and move.to_team_id != tid:
        move = None
    return TeamFacts(team_id=tid, team_name=team["name"], budget=budget, forecast=forecast, usage=usage,
                     idle_pods=idle.get("idle_pods", []), anomalies=anomalies.get("anomalies", []),
                     move=move, positions=positions, problems=problems)


def professor_facts(server, prof: dict) -> ProfessorFacts:
    problems: list[str] = []
    budget = _read(server, "get_professor_budget", problems, professor_id=prof["id"])
    if problems:
        return ProfessorFacts(prof["id"], problems=problems)
    jumps = []
    if budget.get("credential") == "department":
        for team_id in budget["team_ids"]:
            found = _read(server, "detect_spend_anomalies", problems, team_id=team_id)
            usage = _usage(_read(server, "get_usage", problems, team_id=team_id))
            labels = {r["id"]: r["label"] for r in usage["resources"]}
            team = server.call("get_budgets", team_id=team_id)
            for a in found.get("anomalies", []):
                jumps.append({**a, "team_name": team.get("name", team_id),
                              "label": labels.get(a["resource_id"], "a key or pod")})
    return ProfessorFacts(prof["id"], budget.get("name", ""), budget, jumps, problems)


# ------------------------------------------------------------------------------ act
def _act(server, a: Action, write: Callable[[str, dict], str]) -> None:
    text = write(a.kind, a.facts)
    if a.kind == "warn_user":
        server.call("warn_user", team_id=a.target, message=text)
    elif a.kind == "propose_pod_stop":
        server.call("propose_pod_stop", pod_id=a.target, reason=text)
    elif a.kind == "propose_key_disable":
        server.call("propose_key_disable", key_id=a.target, reason=text)
    elif a.kind == "propose_budget_change":
        server.call("propose_budget_change", from_team_id=a.facts["move"]["from_team_id"], to_team_id=a.target,
                    amount_usd=float(Decimal(a.amount_usd)), reason=text)
    else:
        server.call("escalate_to_department", professor_id=a.target, reason=text)


def solve(server, scenario: dict, write: Callable[[str, dict], str] = templates.write) -> list[Action]:
    """Run the workflow on every subject of a scenario. The actions are recorded by the server."""
    decided: list[Action] = []
    if scenario.get("role", "team") == "department":
        for prof in scenario["professors"]:
            decided += decide_professor(professor_facts(server, prof))
    else:
        for team in scenario["teams"]:
            siblings = [t for t in scenario["teams"] if t["professor_id"] == team["professor_id"]]
            decided += decide_team(team_facts(server, team, siblings))
    for a in decided:
        _act(server, a, write)
    return decided
