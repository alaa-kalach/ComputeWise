"""The plain-text wording of every warning and proposal reason. No LLM here.

This is the text the workflow uses today, and the fallback task 4 keeps: if the LLM is down or
its text fails the number check, the action is written with these templates instead.
Every number in the text comes from the facts the workflow read, never from a model.

A proposal's reason has four lines (the same four the agent writes, checked by
app/agent/gates.py reason_missing): ISSUE, EVIDENCE, PROPOSED ACTION, IF IGNORED.
"""
from __future__ import annotations


def usd(value) -> str:
    return f"${float(value):,.2f}"


def _four_lines(issue: str, evidence: str, action: str, ignored: str) -> str:
    return f"ISSUE: {issue}\nEVIDENCE: {evidence}\nPROPOSED ACTION: {action}\nIF IGNORED: {ignored}"


def _runout(forecast: dict) -> str:
    days = forecast.get("days_until_runout")
    if days is None:
        return "before the month ends"
    if days <= 0:
        return "now"
    return f"in about {days:g} days"


def warning(facts: dict) -> str:
    """Tell a team its money will not last, naming what drives the spend."""
    f = facts["forecast"]
    drivers = facts.get("top_drivers") or []
    named = "; ".join(
        f"{d['label']} ({usd(d['last_7_days_usd'])} in the last 7 days)" if d.get("last_7_days_usd")
        else f"{d['label']} ({usd(d['spent_usd'])} this month)"
        for d in drivers) or "no single key or pod stands out"
    return (f"{facts['team_name']} has spent {usd(f['spent_usd'])} of its {usd(f['balance_usd'])} budget "
            f"and is projected to reach {usd(f['projected_total_usd'])} this month, so the money will run out "
            f"{_runout(f)}. Biggest spenders: {named}. Please slow down or ask your professor for a top-up.")


def pod_stop_reason(facts: dict) -> str:
    pod = facts["pod"]
    who = f"{pod['user']}'s " if pod.get("user") else ""
    cost = pod.get("idle_cost_usd")
    return _four_lines(
        f"{who}{pod.get('gpu_type') or 'GPU'} pod in {facts['team_name']} has been idle.",
        f"GPU unused for {pod['idle_hours']:g} hours"
        + (f", costing {usd(cost)} while it did no work" if cost is not None else "")
        + (f" ({usd(pod['hourly_usd'])} an hour)" if pod.get("hourly_usd") is not None else "") + ".",
        "Stop this pod. It can be started again later.",
        "The pod keeps billing every hour while it does nothing.",
    )


def key_disable_reason(facts: dict) -> str:
    a, key = facts["anomaly"], facts["key"]
    ratio = f"{a['ratio']:g} times" if a.get("ratio") else "many times"
    if a.get("kind") == "climb":  # a slow leak: up every day, never one big jump
        return _four_lines(
            f"{key['label']} in {facts['team_name']} has spent more every day for {a['rising_days']} days.",
            f"Latest day {usd(a['latest_usd'])}, up from {usd(a['baseline_usd'])} before the rise ({ratio} higher).",
            "Disable this key. A new key can be issued if the spend was expected.",
            "A leaked or looping key can keep spending until the team's budget is gone.",
        )
    return _four_lines(
        f"{key['label']} in {facts['team_name']} suddenly spent much more than usual.",
        f"Latest day {usd(a['latest_usd'])} against a usual {usd(a['baseline_usd'])} a day ({ratio} higher).",
        "Disable this key. A new key can be issued if the spend was expected.",
        "A leaked or looping key can keep spending until the team's budget is gone.",
    )


def budget_move_reason(facts: dict) -> str:
    move, f = facts["move"], facts["forecast"]
    covers = "covers the shortfall" if move["covers_shortfall"] else "covers part of the shortfall"
    return _four_lines(
        f"{facts['team_name']} is projected to run out of money {_runout(f)}.",
        f"Forecast {usd(f['projected_total_usd'])} against a budget of {usd(f['balance_usd'])}. "
        f"{move['from_name']} will not need {usd(move['giver_spare_usd'])} of its budget this month.",
        f"Move {usd(move['amount_usd'])} from {move['from_name']} to {facts['team_name']}; this {covers}.",
        f"{facts['team_name']} runs out of budget and its keys and pods are stopped.",
    )


def department_reason(facts: dict) -> str:
    """Tell the department admin about one professor: over his ceiling, a spend jump, or both."""
    b, name = facts["budget"], facts["professor_name"]
    issues, evidence, steps = [], [], []
    if b.get("will_exceed_ceiling"):
        issues.append("is projected to go over his ceiling")
        evidence.append(f"Ceiling {usd(b['grant_ceiling_usd'])}, spent {usd(b['spent_usd'])} so far, "
                        f"projected demand {usd(b['projected_demand_usd'])} this month.")
        steps.append("Decide whether to raise his ceiling or ask him to reduce spending.")
    jumps = facts.get("jumps") or []
    if jumps:
        issues.append("has a team whose spend suddenly jumped")
        evidence.append("; ".join(
            f"{j['team_name']}: {j['label']} spent {usd(j['latest_usd'])} on its latest day against a usual "
            f"{usd(j['baseline_usd'])}" for j in jumps) + ".")
        steps.append("Ask him to check the key or pod that jumped.")
    return _four_lines(
        f"{name} " + " and ".join(issues) + ", and the department pays for his spend.",
        " ".join(evidence),
        " ".join(steps),
        "The department keeps paying for this spend, and his teams may run out of money.",
    )


def write(kind: str, facts: dict) -> str:
    """The template text for one action kind."""
    return {
        "warn_user": warning,
        "propose_pod_stop": pod_stop_reason,
        "propose_key_disable": key_disable_reason,
        "propose_budget_change": budget_move_reason,
        "escalate_to_department": department_reason,
    }[kind](facts)