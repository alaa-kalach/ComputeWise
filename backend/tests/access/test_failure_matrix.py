"""Task 25: failures tested end to end, then a harder variant.

1. RunPod is down (an outage). Launching or stopping a pod fails cleanly: the student gets a clear
   503, nothing half-done is recorded, and the same request works once RunPod is back.
2. The harder variant, a timeout AFTER success: RunPod creates the pod but the reply is lost.
   Without care, ComputeWise records nothing, the student launches again, and a second pod runs
   that no budget check, watchdog or dashboard knows about. Here a retry adopts the pod it can
   find on RunPod by its name, so there is exactly one pod, and the student sees it.
"""

from sqlmodel import select

from app.access import pods as pods_mod
from app.adapters.mock import WORLD, MockRunPodAdapter
from app.adapters.base import ProviderUnavailable
from app.models import AuditLog, IssuedResource, ResourceStatus
from tests.access.test_pods import _sync_is_fresh, launch, mock_runpod  # noqa: F401  (fixtures)
from tests.conftest import auth, seed_id

OMAR, FYP1 = seed_id("u_omar"), seed_id("fyp1")


def omars_pods(session) -> list[IssuedResource]:
    session.expire_all()
    return list(session.exec(select(IssuedResource).where(
        IssuedResource.user_id == OMAR, IssuedResource.group_id == FYP1,
        IssuedResource.external_ref.like("mockpod-%"),  # type: ignore[attr-defined]  (the seed's pod is not a mock one)
    )).all())


def pods_on_runpod() -> list[str]:
    return [ref for ref, r in WORLD.resources.items() if ref.startswith("mockpod-")]


def launches(session) -> list[AuditLog]:
    return list(session.exec(select(AuditLog).where(AuditLog.action == "pod.launch")).all())


# ---------------------------------------------------------------- 1. RunPod is down
def test_launch_while_runpod_is_down_fails_cleanly_and_a_retry_works(client, session):
    audits_before = len(launches(session))
    WORLD.outage = True
    r = launch(client)
    assert r.status_code == 503 and "RunPod" in r.json()["detail"]
    assert omars_pods(session) == [] and pods_on_runpod() == [] and len(launches(session)) == audits_before

    WORLD.outage = False  # RunPod is back: the same request now works
    r = launch(client)
    assert r.status_code == 201
    assert len(omars_pods(session)) == 1 and len(pods_on_runpod()) == 1


def test_stop_while_runpod_is_down_keeps_the_pod_as_it_was_and_a_retry_works(client, session):
    pod = launch(client).json()
    WORLD.outage = True
    r = client.post(f"/pods/{pod['id']}/stop", headers=auth("omar"))
    assert r.status_code == 503
    session.expire_all()
    assert session.get(IssuedResource, pod["id"]).status == ResourceStatus.running  # not marked stopped

    WORLD.outage = False
    assert client.post(f"/pods/{pod['id']}/stop", headers=auth("omar")).status_code == 200
    session.expire_all()
    assert session.get(IssuedResource, pod["id"]).status == ResourceStatus.stopped


# ---------------------------------------------------------------- 2. timeout after success
def test_a_lost_reply_is_found_on_runpod_and_adopted_at_once(client, session):
    """RunPod created the pod, the reply was lost, RunPod answers the follow-up lookup."""
    WORLD.lose_next_reply = True
    r = launch(client)
    assert r.status_code == 201  # the student never sees the timeout
    assert len(pods_on_runpod()) == 1 and len(omars_pods(session)) == 1
    assert omars_pods(session)[0].external_ref == pods_on_runpod()[0]
    assert launches(session)[-1].details["adopted"] is True


def test_reply_and_lookup_both_lost_then_a_retry_leaves_exactly_one_pod(client, session, monkeypatch):
    """The hardest case. RunPod created the pod, the reply was lost, and the lookup right after
    failed too. The student is told we could not confirm. When he launches again, the pod is
    adopted instead of a second one being created, and he can see it in his pods."""
    real_find = MockRunPodAdapter.find_by_name
    calls = {"n": 0}

    def flaky_find(self, name):
        calls["n"] += 1
        if calls["n"] == 2:  # 1st: before launching (nothing yet), 2nd: right after the lost reply
            raise ProviderUnavailable("mock: lookup timed out too")
        return real_find(self, name)

    monkeypatch.setattr(MockRunPodAdapter, "find_by_name", flaky_find)
    WORLD.lose_next_reply = True

    r = launch(client)
    assert r.status_code == 503 and r.json()["detail"] == pods_mod.UNCONFIRMED_LAUNCH
    assert len(pods_on_runpod()) == 1  # the pod IS running on RunPod...
    assert omars_pods(session) == []   # ...and ComputeWise does not know it yet

    r = launch(client)  # the student tries again
    assert r.status_code == 201
    assert len(pods_on_runpod()) == 1, "a retry must not create a second pod"
    mine = omars_pods(session)
    assert len(mine) == 1 and mine[0].external_ref == pods_on_runpod()[0]
    assert launches(session)[-1].details["adopted"] is True

    listed = client.get(f"/pods?group_id={FYP1}", headers=auth("omar")).json()  # he can confirm it
    assert [p["id"] for p in listed if p["id"] == str(mine[0].id)] == [str(mine[0].id)]


def test_another_students_pod_is_never_adopted(client, session):
    """Only a pod with THIS student's and team's name is adopted: Sara's lost pod in the same team
    is not Omar's to take."""
    WORLD.lose_next_reply = True
    WORLD.outage = False
    r = client.post("/pods", headers=auth("omar"), json={"group_id": str(FYP1), "gpu_type_id": "RTX A4000",
                                                         "cloud": "community"})
    assert r.status_code == 201
    name = f"cw-{str(FYP1)[:8]}-{str(seed_id('u_sara'))[:8]}"
    assert pods_mod._untracked_pods(session, MockRunPodAdapter(WORLD), name) == []


def test_a_known_pod_is_not_adopted_twice(client, session):
    """Once a pod is recorded, it is no longer 'untracked': a second launch creates a new pod."""
    first = launch(client)
    assert first.status_code == 201
    second = launch(client)
    assert second.status_code in (201, 409)  # 409 only if the budget check refuses a second pod
    if second.status_code == 201:
        assert len(pods_on_runpod()) == 2 and len(omars_pods(session)) == 2
        assert all(not a.details.get("adopted") for a in launches(session))