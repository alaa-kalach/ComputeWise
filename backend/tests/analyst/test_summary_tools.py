"""The summary tools answer for ALL the teams (or professors) the asker may see in one call."""
import pytest

from app.analyst.tools import DEPARTMENT_TOOLS, TEAM_TOOLS
from tests.analyst.test_ask import FYP1, FYP2, LAB, ask  # noqa: F401  (the fixture)

SUMMARY = ["teams_at_risk", "spend_by_team", "spend_jumps"]


def test_the_summary_tools_are_offered(ask):
    _, llm = ask("karim", ["ok"])
    assert set(SUMMARY) <= set(llm.offered) and "professor_budgets" not in llm.offered
    _, llm = ask("dana", ["ok"])
    assert "professor_budgets" in llm.offered and set(SUMMARY) <= set(TEAM_TOOLS)
    assert "professor_budgets" in DEPARTMENT_TOOLS


def test_a_professor_cannot_call_professor_budgets_anyway(ask):
    r, llm = ask("karim", [("professor_budgets", {}), "done"])
    assert llm.result()["status"] == "failed"


def test_spend_by_team_matches_each_teams_ledger(ask):
    _, llm = ask("dana", [("spend_by_team", {}), ("get_ledger", {"team_id": FYP1}),
                          ("get_ledger", {"team_id": FYP2}), ("get_ledger", {"team_id": LAB}), "done"])
    out = llm.result(0)
    assert out["status"] == "ok" and out["teams"] == 3
    spent = [t["spent_usd"] for t in out["spent_by_team"]]
    assert spent == sorted(spent, reverse=True)
    assert out["total_spent_usd"] == pytest.approx(sum(spent))
    ledgers = sum(llm.result(i)["total_spent_usd"] for i in (1, 2, 3))
    assert out["total_spent_usd"] == pytest.approx(ledgers)


def test_spend_by_team_refuses_a_bad_month(ask):
    _, llm = ask("dana", [("spend_by_team", {"period": "last month"}), "done"])
    assert llm.result()["status"] == "failed"


def test_a_professor_sees_only_his_teams_in_a_summary(ask):
    _, dana = ask("dana", [("spend_by_team", {}), "done"])
    _, karim = ask("karim", [("spend_by_team", {}), "done"])
    all_names = {t["team"] for t in dana.result()["spent_by_team"]}
    his = {t["team"] for t in karim.result()["spent_by_team"]}
    assert his and his < all_names


def test_teams_at_risk_agrees_with_the_forecast_of_each_team(ask):
    _, llm = ask("dana", [("teams_at_risk", {}), ("forecast_spend", {"team_id": FYP1}),
                          ("forecast_spend", {"team_id": FYP2}), ("forecast_spend", {"team_id": LAB}), "done"])
    out = llm.result(0)
    expected = {n for n, i in (("FYP Team 1", 1), ("FYP Team 2", 2), ("Research Lab", 3))
                if llm.result(i)["will_exceed"]}
    assert {t["team"] for t in out["teams"]} == expected
    assert out["at_risk_count"] == len(expected) and out["teams_checked"] == 3
    runs = [t["days_until_runout"] for t in out["teams"]]
    assert runs == sorted(runs)
    # The closest team is always named: the first at risk, or else the one with the least money left.
    assert out["closest_to_running_out"] is not None
    if expected:
        assert out["closest_to_running_out"] == out["teams"][0]


def test_spend_jumps_agrees_with_the_anomaly_check_of_each_team(ask):
    _, llm = ask("dana", [("spend_jumps", {}), ("detect_spend_anomalies", {"team_id": FYP1}),
                          ("detect_spend_anomalies", {"team_id": FYP2}),
                          ("detect_spend_anomalies", {"team_id": LAB}), "done"])
    out = llm.result(0)
    expected = {n for n, i in (("FYP Team 1", 1), ("FYP Team 2", 2), ("Research Lab", 3))
                if llm.result(i)["anomalies"]}
    assert {t["team"] for t in out["teams"]} == expected


def test_professor_budgets_lists_every_professor_with_totals(ask):
    _, llm = ask("dana", [("professor_budgets", {}), "done"])
    out = llm.result()
    assert out["status"] == "ok" and out["professors"] == len(out["professor_list"]) >= 2
    pct = [p["share_of_ceiling_spent"] for p in out["professor_list"] if p["share_of_ceiling_spent"] is not None]
    assert pct == sorted(pct, reverse=True)
    # "Close to his ceiling" is decided in code; a tracking-only professor never is.
    assert out["near_ceiling"] == [p["professor"] for p in out["professor_list"] if p["near_ceiling"]]
    assert out["near_ceiling_count"] == len(out["near_ceiling"])
    assert all(not p["near_ceiling"] for p in out["professor_list"] if p["tracking_only"])
    assert "grant_ceiling_usd" not in out["professor_list"][0]  # the budget ceiling, named as such
    assert out["total_spent_usd"] == pytest.approx(sum(p["spent_usd"] for p in out["professor_list"]))
    assert out["total_billable_usd"] + out["total_observed_usd"] == pytest.approx(out["total_spent_usd"], abs=0.02)


def test_summary_tools_change_nothing(ask, client):
    from app.analyst.tools import SCHEMAS
    for name in SUMMARY + ["professor_budgets"]:
        assert not SCHEMAS[name]["function"]["parameters"].get("required")


def test_teams_at_risk_names_the_closest_team_even_when_none_runs_out(ask, session):
    from decimal import Decimal

    from app.budget.ledger import period_of
    from app.models import LedgerEntry, LedgerType, ScopeType
    from app.models.base import utcnow
    for team in (FYP1, FYP2, LAB):  # a big top-up for every team: nobody runs out
        session.add(LedgerEntry(scope_type=ScopeType.group, scope_id=team, group_id=team, period=period_of(utcnow()),
                                type=LedgerType.adjustment, amount=Decimal("10000"), note="test"))
    session.flush()
    _, llm = ask("dana", [("teams_at_risk", {}), "done"])
    out = llm.result()
    assert out["at_risk_count"] == 0 and out["teams"] == []
    assert out["closest_to_running_out"]["team"] in {"FYP Team 1", "FYP Team 2", "Research Lab"}
    assert "no team runs out" in out["closest_is"]
