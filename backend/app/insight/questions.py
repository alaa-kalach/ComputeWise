"""Questions worth asking the analyst about last week (option 2 of the agent additions).

The weekly summary says WHAT happened; these questions send the reader to the chat analyst (the
agent) to find out WHY. They are made by plain code from the same weekly report, so each one is
about something that really happened, and the agent, which only reads, does the investigating.
Shown under the summary on the dashboard and as links in the weekly email.

    suggested_questions(report, audience, team_names)  ->  at most MAX questions
"""
from __future__ import annotations

MAX = 3

GENERAL = {
    "professor": "Which of my teams is closest to running out of budget, and why?",
    "department": "Which professors are close to their budget ceiling?",
}


def _rose(row: dict) -> bool:
    return row["this_week_usd"] > row["last_week_usd"]


def suggested_questions(report: dict, audience: str, team_names: dict[str, str] | None = None) -> list[str]:
    """For a professor: about his teams; for the department: about its professors."""
    names = team_names or {}
    if audience == "professor":
        row = report["rows"][0] if report["rows"] else None
        subjects = [
            {**t, "name": names.get(str(t["team_id"]))} for t in (row["teams"] if row else [])
        ]
        subjects = [s for s in subjects if s["name"]]
        rose = "Why did {name} spend more last week than the week before?"
        top = "What did {name} spend the most on last week?"
    elif audience == "department":
        subjects = [{**r, "name": r.get("professor_name")} for r in report["rows"] if r.get("professor_name")]
        rose = "Why did {name}'s teams spend more last week than the week before?"
        top = "What did {name}'s teams spend the most on last week?"
    else:
        raise ValueError(f"unknown audience: {audience}")

    out: list[str] = []
    risers = sorted((s for s in subjects if _rose(s)),
                    key=lambda s: s["this_week_usd"] - s["last_week_usd"], reverse=True)
    if risers:
        out.append(rose.format(name=risers[0]["name"]))
    spenders = sorted((s for s in subjects if s["this_week_usd"] > 0), key=lambda s: s["this_week_usd"], reverse=True)
    if spenders and (not risers or spenders[0]["name"] != risers[0]["name"]):
        out.append(top.format(name=spenders[0]["name"]))
    out.append(GENERAL[audience])
    return out[:MAX]
