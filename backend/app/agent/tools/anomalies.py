"""detect_spend_anomalies: flag a key or pod whose spend suddenly jumps
above its own recent baseline.

Pure function: numbers in, numbers out.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Mapping, Sequence

from sqlmodel import Session

from app.models import Group

from ._data import daily_spend, month_entries


def detect_spend_anomalies(
    daily_spend_by_resource: Mapping[str, Sequence[float]],
    baseline_days: int = 7,
    factor: float = 3.0,
    min_jump_usd: float = 1.0,
    climb_days: int = 5,
    climb_factor: float = 2.0,
) -> list[dict]:
    """Return resources whose latest day is far above their recent baseline.

    A resource is flagged when its latest day's spend is at least `factor`
    times its baseline (the mean of the `baseline_days` days before it) AND
    exceeds the baseline by at least `min_jump_usd`. The second condition
    stops tiny amounts (a $0.02 key jumping to $0.10) from raising alarms.
    Resources with fewer than 3 days of history are skipped.

    It is also flagged as a CLIMB (a slow leak or a runaway script) when its spend rose on each
    of the last `climb_days` days, the latest day is at least `climb_factor` times the day
    before the climb started, and the rise is at least `min_jump_usd`. A climb never triples
    in one day, so the jump check alone misses it.
    """
    flagged = []
    for resource_id, series in daily_spend_by_resource.items():
        series = list(series)
        if len(series) < 3:
            continue
        latest = series[-1]
        history = series[:-1][-baseline_days:]
        baseline = sum(history) / len(history)
        jump = latest - baseline
        ratio = latest / baseline if baseline > 0 else float("inf")
        if jump >= min_jump_usd and ratio >= factor:
            flagged.append(
                {
                    "resource_id": resource_id,
                    "kind": "spike",
                    "latest_usd": round(latest, 2),
                    "baseline_usd": round(baseline, 2),
                    "ratio": round(ratio, 1) if ratio != float("inf") else None,
                }
            )
        elif len(series) > climb_days:
            start = series[-climb_days - 1]  # the day before the climb
            window = series[-climb_days - 1:]
            rising = all(b > a for a, b in zip(window, window[1:]))
            if rising and start > 0 and latest >= climb_factor * start and latest - start >= min_jump_usd:
                flagged.append(
                    {
                        "resource_id": resource_id,
                        "kind": "climb",
                        "latest_usd": round(latest, 2),
                        "baseline_usd": round(start, 2),  # the day before the climb started
                        "ratio": round(latest / start, 1),
                        "rising_days": climb_days,
                    }
                )
    flagged.sort(key=lambda a: a["latest_usd"] - a["baseline_usd"], reverse=True)
    return flagged


def tool_detect_spend_anomalies(session: Session, team_id: str, now: datetime | None = None) -> dict:
    """Agent tool: flag keys or pods of one team whose latest day jumped, from the ledger."""
    try:
        gid = uuid.UUID(str(team_id))
    except ValueError:
        return {"status": "failed", "detail": f"unknown team: {team_id}"}
    if session.get(Group, gid) is None:  # a team that does not exist must not look like "no anomalies"
        return {"status": "failed", "detail": f"unknown team: {team_id}"}
    now = now or datetime.now(timezone.utc)
    entries = month_entries(session, gid, now)
    by_resource = daily_spend(entries, lambda e: str(e.resource_id), now)
    return {"status": "ok", "team_id": str(gid), "anomalies": detect_spend_anomalies(by_resource)}