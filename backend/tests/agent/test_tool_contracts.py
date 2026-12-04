"""The tool contracts (docs/tool_contracts.md), checked at the interface the agent really uses.

The agent talks to its tools through one door: the loop turns the model's JSON into
`server.call(name, **args)` and the answer goes back to the model. This file sends BAD input
through that door, and input that has gone STALE (the world changed after the model looked),
and checks the contract every time:

    1. the call never raises: the answer is a dict with "status" "ok" or "failed";
    2. a "failed" answer always has a non-empty "detail" the model can act on;
    3. a "failed" call changes nothing in the database (no escalation, no notification, no audit).
"""
import inspect
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

import app.adapters as adapters_pkg
from app.adapters.mock import WORLD
from app.agent.loop import _run_tool
from app.agent.tools_schema import ACTION_TOOLS, READ_TOOLS, ROLE_TOOLS, SCHEMAS
from app.jobs.agent import LiveServer, discover_tools
from app.models import AuditLog, Escalation, IssuedResource, LedgerEntry, Notification, ResourceStatus
from tests.conftest import seed_id

NOW = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
FYP1, FYP2, LAB = str(seed_id("fyp1")), str(seed_id("fyp2")), str(seed_id("research_lab"))
PROF_A = str(seed_id("prof_a"))
OMAR_POD, LINA_POD = str(seed_id("res_omar_pod")), str(seed_id("res_lina_pod"))
SARA_KEY = str(seed_id("res_sara_fyp1_key"))
REASON = ("ISSUE: spend is high\nEVIDENCE: the tools say so\n"
          "PROPOSED ACTION: do the thing\nIF IGNORED: the team runs out")
ALL_TOOLS = set(READ_TOOLS) | set(ACTION_TOOLS)


@pytest.fixture
def mock_providers(monkeypatch):
    monkeypatch.setattr(adapters_pkg, "adapter_mode", lambda: "mock")
    WORLD.reset()
    yield
    WORLD.reset()


@pytest.fixture
def server(session, mock_providers):
    return LiveServer(session, discover_tools())


@pytest.fixture
def door(server):
    """The agent's door: JSON arguments in, the tool's answer out (the loop's own function)."""

    def call(name, args):
        raw = args if isinstance(args, str) else json.dumps(args)
        return _run_tool(server, {"name": name, "arguments": raw}, ALL_TOOLS)[1]

    return call


def rows(session):
    """Everything a failed call must leave alone."""
    return (len(session.exec(select(Escalation)).all()), len(session.exec(select(Notification)).all()),
            len(session.exec(select(AuditLog)).all()), len(session.exec(select(LedgerEntry)).all()))


def assert_contract(out, *, failed: bool):
    assert isinstance(out, dict), out
    assert out.get("status") in ("ok", "failed"), out
    if failed:
        assert out["status"] == "failed", out
        assert isinstance(out.get("detail"), str) and out["detail"].strip(), out


# ------------------------------------------------------------------ 1. the contract matches the code
def test_every_schema_matches_the_real_tool_function():
    """The names the model is shown are the names the function takes (so a call cannot miss)."""
    tools = discover_tools()
    assert ALL_TOOLS <= set(tools)
    for name in ALL_TOOLS:
        params = inspect.signature(tools[name]).parameters
        required = [p for p, v in params.items() if p != "session" and v.default is inspect.Parameter.empty]
        assert required == list(SCHEMAS[name]["parameters"]["required"]), name
        assert SCHEMAS[name]["parameters"]["additionalProperties"] is False, name


def test_every_tool_answers_ok_on_good_input(server):
    """The seed is November 2026, so the date is fixed (the real door uses today's date)."""
    for name, args in [
        ("get_budgets", {"team_id": FYP1}), ("get_usage", {"team_id": FYP1}),
        ("forecast_spend", {"team_id": FYP1}), ("detect_spend_anomalies", {"team_id": FYP1}),
        ("list_idle_pods", {"team_id": FYP1}), ("get_professor_budget", {"professor_id": PROF_A}),
    ]:
        out = server.call(name, now=NOW, **args)
        assert_contract(out, failed=False)
        assert out["status"] == "ok", (name, out)


# ------------------------------------------------------------------ 2. malformed input
BAD_IDS = ["", "nope", "not-a-uuid", "' OR 1=1 --", "a" * 5000, None, 12345, [], {}, str(uuid.uuid4())]


@pytest.mark.parametrize("tool, key", [
    ("get_budgets", "team_id"), ("get_usage", "team_id"), ("forecast_spend", "team_id"),
    ("detect_spend_anomalies", "team_id"), ("list_idle_pods", "team_id"),
    ("get_professor_budget", "professor_id"),
])
@pytest.mark.parametrize("bad", BAD_IDS, ids=lambda b: repr(b)[:20])
def test_a_read_tool_refuses_a_bad_id_and_changes_nothing(door, session, tool, key, bad):
    before = rows(session)
    assert_contract(door(tool, {key: bad}), failed=True)
    assert rows(session) == before


@pytest.mark.parametrize("bad", BAD_IDS, ids=lambda b: repr(b)[:20])
def test_an_action_tool_refuses_a_bad_target_and_changes_nothing(door, session, bad):
    before = rows(session)
    for name, args in [
        ("warn_user", {"team_id": bad, "message": "slow down"}),
        ("propose_pod_stop", {"pod_id": bad, "reason": REASON}),
        ("propose_key_disable", {"key_id": bad, "reason": REASON}),
        ("propose_budget_change", {"from_team_id": bad, "to_team_id": FYP1, "amount_usd": 1, "reason": REASON}),
        ("propose_budget_change", {"from_team_id": FYP1, "to_team_id": bad, "amount_usd": 1, "reason": REASON}),
        ("escalate_to_department", {"professor_id": bad, "reason": REASON}),
    ]:
        assert_contract(door(name, args), failed=True)
    assert rows(session) == before


@pytest.mark.parametrize("bad", [None, "", "   ", 123, ["a"], {"a": 1}])
def test_a_bad_reason_or_message_is_refused_and_changes_nothing(door, session, bad):
    before = rows(session)
    for name, args in [
        ("warn_user", {"team_id": FYP1, "message": bad}),
        ("propose_pod_stop", {"pod_id": OMAR_POD, "reason": bad}),
        ("propose_key_disable", {"key_id": SARA_KEY, "reason": bad}),
        ("propose_budget_change", {"from_team_id": FYP1, "to_team_id": FYP2, "amount_usd": 5, "reason": bad}),
        ("escalate_to_department", {"professor_id": PROF_A, "reason": bad}),
    ]:
        assert_contract(door(name, args), failed=True)
    assert rows(session) == before


@pytest.mark.parametrize("args", [
    "{not json", "[1, 2]", '"a string"', "42", "null",       # the arguments are not a JSON object
    {}, {"wrong_name": FYP1}, {"team_id": FYP1, "extra": 1},  # missing, misspelled, extra argument
])
def test_malformed_arguments_come_back_as_a_failure_the_model_can_read(door, session, args):
    before = rows(session)
    assert_contract(door("get_budgets", args), failed=True)
    assert rows(session) == before


def test_an_unknown_tool_and_a_forbidden_tool_are_refused(session, mock_providers):
    server = LiveServer(session, discover_tools())
    for name in ["stop_pod", "disable_key", "raise_budget", "drop_table", ""]:
        out = _run_tool(server, {"name": name, "arguments": "{}"}, set(ROLE_TOOLS["team"]))[1]
        assert_contract(out, failed=True)
    # a real tool that this kind of run may not use (the department's tool, in a team run)
    out = _run_tool(server, {"name": "escalate_to_department", "arguments": json.dumps(
        {"professor_id": PROF_A, "reason": REASON})}, set(ROLE_TOOLS["team"]))[1]
    assert_contract(out, failed=True)


# ------------------------------------------------------------------ 3. stale input
# "Stale" here: the model looked at the world, then the world changed before it acted.
def test_a_proposal_to_stop_a_pod_that_is_already_stopped_is_refused(door, session):
    before = rows(session)
    out = door("propose_pod_stop", {"pod_id": LINA_POD, "reason": REASON})  # the seed's stopped pod
    assert_contract(out, failed=True)
    assert "stopped" in out["detail"]
    assert rows(session) == before


def test_a_pod_stopped_after_the_model_looked_is_refused(door, session):
    pod = session.get(IssuedResource, uuid.UUID(OMAR_POD))
    assert door("propose_pod_stop", {"pod_id": OMAR_POD, "reason": REASON}) is not None  # it was running
    pod.status = ResourceStatus.terminated  # now someone terminates it
    session.add(pod)
    session.flush()
    before = rows(session)
    out = door("propose_pod_stop", {"pod_id": OMAR_POD, "reason": REASON + " "})
    assert_contract(out, failed=True)
    assert "terminated" in out["detail"]
    assert rows(session) == before


def test_a_key_disabled_after_the_model_looked_is_refused(door, session):
    key = session.get(IssuedResource, uuid.UUID(SARA_KEY))
    key.status = ResourceStatus.disabled
    session.add(key)
    session.flush()
    before = rows(session)
    out = door("propose_key_disable", {"key_id": SARA_KEY, "reason": REASON})
    assert_contract(out, failed=True)
    assert "disabled" in out["detail"]
    assert rows(session) == before


def test_a_budget_move_for_money_the_giver_no_longer_has_is_refused(server, session):
    """FYP Team 2 has $9 left (Nov 10). The model read that; now it asks for more than that."""
    before = rows(session)
    out = server.call("propose_budget_change", from_team_id=FYP2, to_team_id=FYP1, amount_usd=9.01,
                      reason=REASON, now=NOW)
    assert_contract(out, failed=True)
    assert "left" in out["detail"]
    assert rows(session) == before


def test_the_same_proposal_twice_is_ok_once_and_a_plain_no_the_second_time(door, session):
    first = door("propose_pod_stop", {"pod_id": OMAR_POD, "reason": REASON})
    again = door("propose_pod_stop", {"pod_id": OMAR_POD, "reason": REASON})
    assert first["status"] == "ok" and first["created"] is True
    assert again["status"] == "ok" and again["created"] is False and "Do not propose it again" in again["detail"]
    assert len(session.exec(select(Escalation)).all()) == 1
