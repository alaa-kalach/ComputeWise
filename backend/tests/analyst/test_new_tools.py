"""The analyst tools added on Dec 5: recent_activity, compare_teams/months/professors, account_limits, and the counts
and totals the department tools now give (so the model never counts or adds)."""
from decimal import Decimal

from app.core.audit import write_audit
from tests.analyst.test_ask import FYP1, FYP2, LAB, ask  # noqa: F401  (the fixture)
from tests.conftest import seed_id


def _stop_and_delete(session):
    """A stop and a delete on Karim's teams, like the Dec 5 dashboard (the chat said "none")."""
    write_audit(session, seed_id("u_omar"), "pod.stop", "issued_resource", seed_id("res_omar_pod"),
                {"group_id": FYP1, "user_id": seed_id("u_omar"), "by": "owner"})
    write_audit(session, seed_id("u_lina"), "pod.terminate", "issued_resource", seed_id("res_lina_pod"),
                {"group_id": FYP2, "user_id": seed_id("u_lina"), "by": "owner"})
    session.flush()


def test_recent_activity_covers_all_my_teams_and_keeps_stop_and_delete_apart(ask, session):
    _stop_and_delete(session)
    _, llm = ask("karim", [("recent_activity", {"what": "pods", "period": "last_7_days"}), "done"])
    out = llm.result()
    assert out["status"] == "ok" and out["shown_on_the_dashboard_in"] == "Recent activity"
    assert out["count_by_action"] == {"pod stopped (disk kept)": 1, "pod deleted (disk gone)": 1}
    teams = {ln["team"] for ln in out["lines"]}
    assert teams == {"FYP Team 1", "FYP Team 2"}  # both of his teams, in one call
    stop = next(ln for ln in out["lines"] if ln["action"].startswith("pod stopped"))
    assert stop["text"] == "Stopped Omar Itani's pod (RTX A4000)" and stop["by"] == "Omar Itani"


def test_recent_activity_stays_in_scope(ask, session):
    _stop_and_delete(session)
    _, llm = ask("rania", [("recent_activity", {"what": "pods", "period": "last_7_days"}), "done"])
    assert llm.result()["events"] == 0  # Karim's teams are not hers
    _, llm = ask("rania", [("recent_activity", {"team_id": str(FYP1)}), "done"])
    assert llm.result()["status"] == "failed"


def test_recent_activity_for_the_department_includes_its_own_changes(ask, client, session):
    from sqlmodel import select

    from app.models import CredentialGrant
    grant = session.exec(select(CredentialGrant).where(
        CredentialGrant.credential_id == seed_id("cred_dept_rp"), CredentialGrant.professor_id == seed_id("prof_b"))).one()
    from tests.conftest import auth
    assert client.patch(f"/credentials/{seed_id('cred_dept_rp')}/grants/{grant.id}", headers=auth("dana"),
                        json={"ceiling_usd": "120"}).status_code == 200
    _, llm = ask("dana", [("recent_activity", {"what": "department", "period": "last_7_days"}), "done"])
    out = llm.result()
    assert out["count_by_action"].get("account limit changed") == 1
    _, karim = ask("karim", [("recent_activity", {"what": "department", "period": "last_7_days"}), "done"])
    assert karim.result()["events"] == 0  # a professor never sees department changes


def test_recent_activity_refuses_an_unknown_kind(ask):
    _, llm = ask("karim", [("recent_activity", {"what": "everything"}), "done"])
    assert llm.result()["status"] == "failed"


def test_compare_spend_does_the_subtraction(ask):
    _, llm = ask("karim", [("compare_teams", {"team_a": str(FYP2), "team_b": str(FYP1)}), "done"])
    out = llm.result()
    # Seed, this month: FYP Team 2 spent $41.00, FYP Team 1 $20.80.
    assert out["a"]["spent_usd"] == 41.0 and out["b"]["spent_usd"] == 20.8
    assert out["a_minus_b_usd"] == 20.2 and out["change_percent"] == round(20.2 / 20.8 * 100, 1)


def test_compare_spend_across_months_and_scope(ask):
    from app.budget.ledger import period_of, prev_period
    from app.models.base import utcnow
    now = period_of(utcnow())
    _, llm = ask("karim", [("compare_months", {"month_b": prev_period(now)}), "done"])
    out = llm.result()
    assert out["a"]["month"] == now and out["b"]["month"] == prev_period(now)
    assert out["a_minus_b_usd"] == round(out["a"]["spent_usd"] - out["b"]["spent_usd"], 2)
    _, llm = ask("karim", [("compare_teams", {"team_a": str(LAB), "team_b": str(FYP1)}), "done"])
    assert llm.result()["status"] == "failed"  # Rania's team


def test_account_limits_for_the_department_only(ask):
    _, llm = ask("dana", [("account_limits", {}), "done"])
    out = llm.result()
    assert out["status"] == "ok" and out["grants"] == 3 and out["limits_reached"] == 0
    by = {(r["professor"], r["account"]): r for r in out["limits"]}
    rp_a = by[("Prof. Karim Nassar", "CS Department RunPod")]
    assert rp_a["monthly_limit_usd"] == 300.0 and rp_a["spent_this_month_usd"] == 53.3 and rp_a["left_usd"] == 246.7
    _, karim = ask("karim", [("account_limits", {}), "done"])
    assert karim.result()["status"] == "failed"  # not a professor's tool


def test_department_tools_give_counts_and_totals(ask):
    _, llm = ask("dana", [("list_professors", {}), ("get_spend_by_account", {}), "done"])
    profs, accounts = llm.result(0), llm.result(1)
    assert profs["professor_count"] == len(profs["professors"]) == 2
    assert profs["professors"][0]["name"] == "Prof. Karim Nassar" and profs["professors"][0]["teams"] == 2
    assert profs["team_count"] == 3
    assert list(accounts)[2:4] == ["openrouter_total_usd", "runpod_total_usd"]  # the totals come first
    assert Decimal(str(accounts["openrouter_total_usd"])) + Decimal(str(accounts["runpod_total_usd"])) == \
        Decimal(str(accounts["total_spent_usd"]))


def test_the_professor_budget_says_budget_ceiling(ask):
    _, llm = ask("dana", [("get_professor_budget", {"professor_id": str(seed_id("prof_a"))}), "done"])
    out = llm.result()
    assert out["budget_ceiling_usd"] == 400.0 and "grant_ceiling_usd" not in out


def test_this_month_starts_on_the_first(ask, session):
    """"This month" is not the last 30 days (Dec 5: a stop from November was listed as this month)."""
    from datetime import datetime, timedelta, timezone

    from app.models import AuditLog
    now = datetime.now(timezone.utc)
    last_month = now.replace(day=1) - timedelta(days=2)
    session.add(AuditLog(actor_id=seed_id("u_omar"), action="pod.stop", target_type="issued_resource",
                         target_id=str(seed_id("res_omar_pod")), details={"group_id": str(FYP1)}, at=last_month))
    session.flush()
    _, llm = ask("karim", [("recent_activity", {"what": "pods", "period": "this_month"}),
                           ("recent_activity", {"what": "pods", "period": "last_month"}), "done"])
    this, last = llm.result(0), llm.result(1)
    assert this["from"] == now.replace(day=1).date().isoformat()
    assert all(ln["at"] >= this["from"] for ln in this["lines"])
    assert any(ln["action"].startswith("pod stopped") and ln["at"][:10] == last_month.date().isoformat()
               for ln in last["lines"])
    _, bad = ask("karim", [("recent_activity", {"period": "forever"}), "done"])
    assert bad.result()["status"] == "failed"


def test_deleted_teams_say_so(ask, client):
    from tests.conftest import auth
    r = client.post("/groups", headers=auth("karim"), json={"name": "Gone Soon"})
    gid = r.json()["id"]
    assert client.delete(f"/groups/{gid}", headers=auth("karim")).status_code == 204
    _, llm = ask("karim", [("spend_by_team", {}), ("list_my_teams", {}), "done"])
    assert "Gone Soon (deleted)" in {t["team"] for t in llm.result(0)["spent_by_team"]}
    assert any(t["name"] == "Gone Soon" and t.get("deleted") for t in llm.result(1)["teams"])


def test_compare_spend_between_professors_for_the_department(ask):
    _, llm = ask("dana", [("compare_professors", {"professor_a": str(seed_id("prof_a")), "professor_b": str(seed_id("prof_b"))}), "done"])
    out = llm.result()
    # Seed, this month: Karim's teams $61.80, Rania's $37.20.
    assert out["a"]["spent_usd"] == 61.8 and out["b"]["spent_usd"] == 37.2 and out["a_minus_b_usd"] == 24.6
    assert "Karim" in out["a"]["what"]
    _, karim = ask("karim", [("compare_professors", {"professor_a": str(seed_id("prof_a")), "professor_b": str(seed_id("prof_b"))}), "done"])
    assert karim.result()["status"] == "failed"  # department only


def test_spend_by_account_gives_the_billable_share(ask):
    _, llm = ask("dana", [("get_spend_by_account", {}), "done"])
    out = llm.result()
    assert out["billable_percent"] == round(out["billable_spent_usd"] / out["total_spent_usd"] * 100, 1)


def test_compare_months_needs_no_arguments(ask):
    _, llm = ask("karim", [("compare_months", {}), ("compare_teams", {"team_a": str(FYP1), "team_b": str(FYP1)}), "done"])
    out = llm.result(0)
    # Seed: Karim's teams $61.80 this month, $50.00 last month (FYP Team 2's pod). No arguments needed.
    assert out["a"]["spent_usd"] == 61.8 and out["b"]["spent_usd"] == 50.0 and out["a_minus_b_usd"] == 11.8
    same = llm.result(1)  # a team against itself: refused, never "the same both months"
    assert same["status"] == "failed" and "the same" in same["detail"]


def test_professor_budgets_gives_each_bill(ask):
    _, llm = ask("dana", [("professor_budgets", {}), "done"])
    bills = {b["professor"]: b["bill_usd"] for b in llm.result()["bill_each_professor"]}
    assert bills == {"Prof. Karim Nassar": 61.8, "Prof. Rania Khoury": 22.0}  # department accounts only


def test_the_ledger_keeps_top_ups_apart(ask):
    _, llm = ask("karim", [("get_ledger", {"team_id": str(FYP1)}), "done"])
    out = llm.result()
    # FYP Team 1 this month: a $50 budget, a $50 rollover, members' own limits; no top-up.
    assert out["top_ups_and_corrections"] == [] and out["top_ups_and_corrections_count"] == 0
    assert out["rolled_over"] and out["monthly_budget"]


def test_a_professors_all_team_results_say_they_are_only_his(ask):
    _, llm = ask("karim", [("spend_by_team", {}), ("list_my_teams", {}), "done"])
    for i in (0, 1):
        assert llm.result(i)["scope"] == "only your own 2 teams; other professors' teams are not visible to you"
    _, dana = ask("dana", [("spend_by_team", {}), "done"])
    assert "scope" not in dana.result()  # the department sees the whole department


def test_spend_by_team_lists_the_teams_with_no_spend(ask, client):
    from tests.conftest import auth
    r = client.post("/groups", headers=auth("karim"), json={"name": "Idle Team"})
    assert r.status_code == 201
    _, llm = ask("karim", [("spend_by_team", {}), "done"])
    out = llm.result()
    assert out["no_spend"] == ["Idle Team"] and out["no_spend_count"] == 1
