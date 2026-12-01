"""Long-stopped RunPod pods (Person 2): a stopped pod keeps its disk, and the disk is billed.

A pod left stopped for weeks quietly costs storage and holds files nobody looks at. Each
sync (every 5 minutes) this step checks every stopped pod:

    stopped WARN_AFTER_DAYS (23)    -> a notification to the pod's team, naming the student:
                                       start the pod and save your files from /workspace
    stopped PROPOSE_AFTER_DAYS (30) -> a propose_pod_terminate escalation to the professor;
                                       nothing is deleted until the professor approves it

Rule-based on purpose: whether someone's files may be deleted should not depend on a model.
The professor's approval is the only thing that terminates a pod (D3: never the watchdog).

"Stopped since" comes from the audit log: the newest pod.stop entry, or pod.state_sync with
now=stopped when RunPod stopped it without us. Every way a pod gets stopped writes one of the
two. A pod with neither (stopped before auditing existed) starts counting from the first sync
that sees it, so it is never flagged early.

Each warning and proposal is sent once per stop: the pod's details remember which stop it was
for (the stop's time). Starting the pod and stopping it again is a new stop, so the clock and
the flags start over.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlmodel import Session, select

from app.core.audit import write_audit
from app.insight.wiring import escalation_service
from app.models import AuditLog, Group, IssuedResource, Notification, Provider, ResourceStatus, User

WARN_AFTER_DAYS = 23
PROPOSE_AFTER_DAYS = 30
KIND = "propose_pod_terminate"


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def stopped_since(session: Session, res: IssuedResource, now: datetime) -> datetime:
    """When this stopped pod was stopped: its newest stop in the audit log, else the first
    sync that saw it stopped (remembered in details["stopped_seen_at"])."""
    entries = session.exec(
        select(AuditLog)
        .where(AuditLog.target_type == "issued_resource", AuditLog.target_id == str(res.id),
               AuditLog.action.in_(("pod.stop", "pod.state_sync")))  # type: ignore[attr-defined]
        .order_by(AuditLog.at.desc())  # type: ignore[attr-defined]
    ).all()
    for e in entries:
        if e.action == "pod.stop" or (e.details or {}).get("now") == ResourceStatus.stopped.value:
            return e.at
    seen = _parse((res.details or {}).get("stopped_seen_at"))
    if seen is None:
        seen = now
        res.details = {**(res.details or {}), "stopped_seen_at": now.isoformat()}
        session.add(res)
    return seen


def _storage_per_month(res: IssuedResource) -> Decimal | None:
    rate = (res.details or {}).get("storage_cost_per_hr")
    if rate is None:
        return None
    return (Decimal(str(rate)) * 24 * 30).quantize(Decimal("0.01"))


def _describe(res: IssuedResource, owner: str) -> tuple[str, str]:
    gpu = (res.details or {}).get("gpu_type") or "GPU"
    month = _storage_per_month(res)
    cost = f" Its disk still costs about ${month} a month." if month is not None else ""
    return f"{owner}'s pod ({gpu})", cost


def _warning_text(res: IssuedResource, owner: str, days: int) -> str:
    pod, cost = _describe(res, owner)
    return (f"{pod} has been stopped for {days} days.{cost} If you still need its files, start the "
            f"pod and save them from /workspace, or terminate it yourself. After {PROPOSE_AFTER_DAYS} "
            f"days your professor will be asked to delete it, and its files would be lost.")


def _proposal_reason(res: IssuedResource, owner: str, days: int, since: datetime, warned: bool) -> str:
    pod, cost = _describe(res, owner)
    told = (f"The team was warned at {WARN_AFTER_DAYS} days to save its files."
            if warned else "The team has been warned to save its files.")
    return "\n".join([
        f"ISSUE: {pod} has been stopped for {days} days and still keeps its disk.",
        f"EVIDENCE: stopped since {since:%Y-%m-%d} (audit log).{cost} {told}",
        "PROPOSED ACTION: terminate the pod; this deletes the pod and its disk for good.",
        "IF IGNORED: the disk keeps costing storage every month for a pod nobody uses.",
    ])


def flag_long_stopped_pods(session: Session, now: datetime) -> dict[str, int]:
    """Warn and propose for every stopped pod past the thresholds. Does not commit."""
    out = {"warned": 0, "proposed": 0}
    pods = session.exec(
        select(IssuedResource).where(IssuedResource.provider == Provider.runpod,
                                     IssuedResource.status == ResourceStatus.stopped)
    ).all()
    for res in pods:
        since = stopped_since(session, res, now)
        days = (now - since) // timedelta(days=1)
        if days < WARN_AFTER_DAYS:
            continue
        d = res.details or {}
        stop_key = since.isoformat()
        owner_user = session.get(User, res.user_id)
        owner = owner_user.name if owner_user else "A member"

        warned_now = False
        if d.get("stale_warned_for") != stop_key:
            session.add(Notification(group_id=res.group_id, message=_warning_text(res, owner, days),
                                     level="warning"))
            write_audit(session, None, "pod.stale_warn", "issued_resource", res.id,
                        {"group_id": res.group_id, "user_id": res.user_id, "stopped_days": days})
            d = {**d, "stale_warned_for": stop_key}
            out["warned"] += 1
            warned_now = True

        if days >= PROPOSE_AFTER_DAYS and d.get("stale_proposed_for") != stop_key:
            group = session.get(Group, res.group_id)
            if group is not None:
                reason = _proposal_reason(res, owner, days, since, warned=not warned_now)
                _, created = escalation_service(session).create(
                    kind=KIND, target=str(res.id), reason=reason, professor_id=str(group.professor_id),
                    team_id=str(group.id), actor_id="system")
                d = {**d, "stale_proposed_for": stop_key}
                out["proposed"] += int(created)

        res.details = d  # JSONB: a new dict so SQLAlchemy sees the change
        session.add(res)
    return out