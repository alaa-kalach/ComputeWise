"""summarize() for task 12, on plain rows: no database."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.insight.proposal_stats import summarize

T0 = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)


def row(kind, status, hours=None, note="", at=T0):
    return SimpleNamespace(kind=kind, status=status, created_at=at, note=note,
                           decided_at=at + timedelta(hours=hours) if hours is not None else None)


def test_counts_rates_and_time_to_decide():
    out = summarize([
        row("propose_pod_stop", "approved", 2),
        row("propose_pod_stop", "approved", 4),
        row("propose_pod_stop", "rejected", 10, "Still training, leave it"),
        row("propose_pod_stop", "pending"),
        row("propose_key_disable", "failed", 1),  # approved, then disabling failed: still a yes
        row("propose_key_disable", "rejected", 3, "That spike was planned"),
    ])
    assert (out["total"], out["decided"], out["waiting"]) == (6, 5, 1)
    assert out["approval_rate"] == 0.6  # 3 yes of 5 decided
    pods, keys = out["kinds"]
    assert pods["kind"] == "propose_pod_stop" and pods["label"] == "Stop a pod"
    assert (pods["approved"], pods["rejected"], pods["pending"], pods["decided"]) == (2, 1, 1, 3)
    assert pods["approval_rate"] == 0.667 and pods["median_hours_to_decide"] == 4.0
    assert keys["approval_rate"] == 0.5 and keys["failed"] == 1


def test_latest_rejections_first_with_their_notes():
    rows = [row("propose_pod_stop", "rejected", h, f"note {h}") for h in range(1, 9)]
    notes = [r["note"] for r in summarize(rows)["recent_rejections"]]
    assert notes == ["note 8", "note 7", "note 6", "note 5", "note 4"]  # 5 newest


def test_nothing_decided_yet():
    out = summarize([row("escalate_to_department", "pending")])
    assert out["approval_rate"] is None and out["kinds"][0]["approval_rate"] is None
    assert out["kinds"][0]["median_hours_to_decide"] is None and out["recent_rejections"] == []
    assert summarize([]) == {"total": 0, "decided": 0, "waiting": 0, "approval_rate": None,
                             "kinds": [], "recent_rejections": []}
