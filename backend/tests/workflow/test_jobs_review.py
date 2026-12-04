"""Task 5: POST /jobs/agent runs the workflow by default, and the agent when REVIEW_MODE=agent.
The model is a fake that always fails, so every text is the template: no real model, no cost."""
import uuid
from datetime import datetime, timezone

import pytest

import app.adapters as adapters_pkg
from app.adapters.mock import WORLD
from app.jobs import agent as job
from app.main import app
from tests.conftest import seed_id

SECRET = "job-secret-for-tests"
H = {"X-Job-Secret": SECRET}
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)


class DownLLM:
    """A model that is down: the workflow must carry on with the template text."""

    def chat(self, messages, tools=None, cache_tag=""):
        raise ConnectionError("model is down")


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv("JOB_SECRET", SECRET)
    monkeypatch.delenv("REVIEW_MODE", raising=False)
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")
    WORLD.reset()
    app.dependency_overrides[job.get_llm] = lambda: DownLLM()
    yield
    app.dependency_overrides.pop(job.get_llm, None)
    WORLD.reset()


def test_the_default_mode_is_the_workflow(client):
    r = client.post("/jobs/agent", json={"team_id": str(seed_id("fyp2"))}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mode"] == "workflow" and out["subject"]["name"] == "FYP Team 2"
    assert {"actions", "results", "problems", "text", "summary", "period"} <= set(out)
    assert "tools_used" not in out  # that field belongs to the agent


def test_a_professor_run_goes_through_the_workflow_too(client):
    r = client.post("/jobs/agent", json={"professor_id": str(seed_id("prof_a"))}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "workflow" and r.json()["subject"]["name"]


def test_a_down_model_never_stops_the_review(session, fresh_sync):
    out = job.run_review_workflow(session, team_id=seed_id("fyp2"), llm=DownLLM(), now=NOW)
    assert out["problems"] == [] and out["actions"], "FYP Team 2 should get an action"
    assert all(r["status"] == "ok" for r in out["results"])
    t = out["text"]
    assert t["llm_used"] == 0 and t["template_used"] == len(out["actions"])
    assert set(t["fallback_reasons"]) == {"llm_error: ConnectionError"}


def test_running_it_twice_creates_nothing_new_the_second_time(session, fresh_sync):
    first = job.run_review_workflow(session, team_id=seed_id("fyp2"), llm=DownLLM(), now=NOW)
    assert any(r.get("created") or r.get("sent") for r in first["results"])
    second = job.run_review_workflow(session, team_id=seed_id("fyp2"), llm=DownLLM(), now=NOW)
    assert not any(r.get("created") or r.get("sent") for r in second["results"])
    assert "0 new" in second["summary"]


def test_unknown_team_and_professor_are_404(client):
    assert client.post("/jobs/agent", json={"team_id": str(uuid.uuid4())}, headers=H).status_code == 404
    assert client.post("/jobs/agent", json={"professor_id": str(uuid.uuid4())}, headers=H).status_code == 404


def test_the_secret_still_protects_the_workflow(client):
    body = {"team_id": str(seed_id("fyp2"))}
    assert client.post("/jobs/agent", json=body).status_code == 401
    assert client.post("/jobs/agent", json=body, headers={"X-Job-Secret": "nope"}).status_code == 401


def test_a_bad_review_mode_is_refused_not_guessed(client, monkeypatch):
    monkeypatch.setenv("REVIEW_MODE", "banana")
    r = client.post("/jobs/agent", json={"team_id": str(seed_id("fyp2"))}, headers=H)
    assert r.status_code == 503 and "REVIEW_MODE" in r.text


def test_agent_mode_still_runs_the_agent(client, monkeypatch):
    monkeypatch.setenv("REVIEW_MODE", "agent")
    app.dependency_overrides[job.get_tools] = lambda: {}  # no tools: the agent path answers 503
    try:
        r = client.post("/jobs/agent", json={"team_id": str(seed_id("fyp2"))}, headers=H)
    finally:
        app.dependency_overrides.pop(job.get_tools, None)
    assert r.status_code == 503 and "agent tools are not ready" in r.text
