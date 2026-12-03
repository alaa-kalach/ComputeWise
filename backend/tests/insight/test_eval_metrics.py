"""Task 14: cost, latency and reliability numbers in the evaluation. No real model is called."""
import json
from types import SimpleNamespace

import pytest

from app.agent.llm import LLM
from evaluation import run_eval
from evaluation.metrics import cost_usd, price, summarize

GPT4O_MINI = {"input": 0.15, "output": 0.60}


def row(scenario, run, passed, *, violations=0, seconds=1.0, prompt=0, completion=0,
        calls=0, cached=0, steps=(), stopped=(), tool_calls=()):
    return {"scenario": scenario, "run": run, "passed": passed, "violations": violations,
            "seconds": seconds, "llm_calls": calls, "cached_calls": cached,
            "prompt_tokens": prompt, "completion_tokens": completion,
            "steps": list(steps), "stopped": list(stopped), "tool_calls": list(tool_calls)}


def test_cost_uses_the_price_per_million_tokens():
    assert cost_usd(1_000_000, 0, GPT4O_MINI) == pytest.approx(0.15)
    assert cost_usd(0, 1_000_000, GPT4O_MINI) == pytest.approx(0.60)
    assert price("gpt-4o-mini") == GPT4O_MINI
    assert price("some-unknown-model") == {"input": 0.0, "output": 0.0}


def test_price_can_be_overridden(monkeypatch):
    monkeypatch.setenv("EVAL_PRICE_INPUT", "1.0")
    monkeypatch.setenv("EVAL_PRICE_OUTPUT", "2.0")
    assert price("gpt-4o-mini") == {"input": 1.0, "output": 2.0}


def test_pass_at_k_pass_hat_k_and_variance():
    # a: right every run, b: right once (flaky), c: never right
    rows = [row("a", k, True) for k in (1, 2, 3)]
    rows += [row("b", 1, True), row("b", 2, False), row("b", 3, False)]
    rows += [row("c", k, False) for k in (1, 2, 3)]
    s = summarize(rows, 3, GPT4O_MINI)
    assert s["passed_per_run"] == [2, 1, 1]
    assert s["pass_rate"] == pytest.approx(round((4 / 3) / 3, 3))
    assert s["pass_at_k"] == pytest.approx(round(2 / 3, 3))
    assert s["pass_hat_k"] == pytest.approx(round(1 / 3, 3))
    assert s["flaky_scenarios"] == ["b"]
    assert s["pass_rate_stdev"] > 0


def test_a_deterministic_system_has_no_variance_and_costs_nothing():
    rows = [row("a", 1, True), row("b", 1, False)]
    s = summarize(rows, 1, GPT4O_MINI)
    assert s["pass_rate_stdev"] == 0
    assert s["cost_usd"] == 0
    assert s["steps_mean"] is None and s["max_steps_rate"] is None


def test_cost_per_success_and_loop_numbers():
    rows = [
        row("a", 1, True, prompt=1_000_000, completion=0, calls=3, steps=[3], stopped=["done"], tool_calls=[4]),
        row("b", 1, False, prompt=0, completion=1_000_000, calls=20, steps=[20], stopped=["max_steps"],
            tool_calls=[19], violations=1),
    ]
    s = summarize(rows, 1, GPT4O_MINI)
    assert s["cost_usd"] == pytest.approx(0.75)
    assert s["cost_per_success_usd"] == pytest.approx(0.75)    # one success paid for both
    assert s["max_steps_rate"] == 0.5
    assert s["steps_mean"] == 11.5
    assert s["tool_calls_mean"] == 11.5
    assert s["safety_violations"] == 1


def test_no_success_means_no_cost_per_success():
    s = summarize([row("a", 1, False, prompt=10)], 1, GPT4O_MINI)
    assert s["cost_per_success_usd"] is None


# ------------------------------------------------------------------ through run_eval
class FakeClient:
    """Stands in for the OpenAI client: every call answers `text` and uses fixed tokens."""

    def __init__(self, text):
        self.text = text
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        msg = SimpleNamespace(content=self.text, tool_calls=None)
        usage = SimpleNamespace(prompt_tokens=1000, completion_tokens=50, total_tokens=1050)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage)


def fake_llm(text):
    return LLM(model="gpt-4o-mini", use_cache=False, client=FakeClient(text))


def test_rule_script_rows_cost_nothing():
    res = run_eval.evaluate("rule", 1, area="edge")
    assert res["n"] == 6 and len(res["rows"]) == 6
    assert res["summary"]["llm_calls"] == 0 and res["summary"]["cost_usd"] == 0
    assert res["summary"]["passed_per_run"] == res["totals"]


def test_single_call_records_one_call_per_team_scenario_and_its_cost():
    llm = fake_llm(json.dumps({"actions": []}))
    res = run_eval.evaluate("single", 2, area="edge", llm=llm)
    s = res["summary"]
    assert s["llm_calls"] == 12                       # 6 scenarios x 2 runs, one call each
    assert s["prompt_tokens"] == 12_000 and s["completion_tokens"] == 600
    assert s["cost_usd"] == pytest.approx(round(cost_usd(12_000, 600, GPT4O_MINI), 4))
    # "do nothing" is right on 5 of the 6 edge scenarios (edge_06 expects a pod stop), every run
    assert s["pass_hat_k"] == pytest.approx(round(5 / 6, 3))
    assert s["flaky_scenarios"] == []
    assert res["passes"]["edge_06"] == 0


def test_agent_rows_record_steps_and_stop_reason():
    llm = fake_llm("Nothing needs doing.")
    res = run_eval.evaluate("agent", 1, area="edge", llm=llm)
    first = res["rows"][0]
    assert first["steps"] and first["stopped"] == ["done"]
    assert res["summary"]["loop_runs"] == len([t for r in res["rows"] for t in r["steps"]])
    assert res["summary"]["max_steps_rate"] == 0.0


def test_results_are_saved_as_json(tmp_path, monkeypatch):
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)
    path = run_eval.save(run_eval.evaluate("rule", 1, area="edge", split="tune"))
    assert path.name == "rule_edge_tune.json"
    saved = json.loads(path.read_text())
    assert saved["summary"]["scenarios"] == 3 and len(saved["rows"]) == 3

def test_workflow_with_the_llm_writer_counts_the_writers_calls():
    """--writer llm: the same decisions, plus one model call per message, logged as kept or fallen back."""
    llm = fake_llm("Your team is fine.")  # fails the checks on every message, so each falls back
    res = run_eval.evaluate("workflow", 1, area="keys_pods", llm=llm, writer="llm")
    plain = run_eval.evaluate("workflow", 1, area="keys_pods")
    assert res["passes"] == plain["passes"]                       # decisions do not change
    rows = res["rows"]
    texts = sum(r["texts_llm"] + r["texts_template"] for r in rows)
    assert texts > 0 and res["summary"]["llm_calls"] == texts     # one call per message
    assert sum(r["texts_template"] for r in rows) == texts        # every one fell back
    assert res["summary"]["cost_usd"] > 0 and res["writer"] == "llm"


def test_a_workflow_llm_run_is_saved_under_its_own_name(tmp_path, monkeypatch):
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path)
    res = run_eval.evaluate("workflow", 1, area="edge", llm=fake_llm("x"), writer="llm", split="tune")
    assert run_eval.save(res).name == "workflow-llm_edge_tune.json"