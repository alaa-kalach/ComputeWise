"""Score a system on every scenario, with cost, latency and reliability numbers (task 14).

From the repo root:
    python3 -m evaluation.run_eval --system rule
    export OPENAI_API_KEY=...
    python3 -m evaluation.run_eval --system single --runs 3
    python3 -m evaluation.run_eval --system agent  --runs 3
    python3 -m evaluation.run_eval --system agent --runs 1 --area keys_pods
    python3 -m evaluation.run_eval --system workflow            # rules in code, no model, one run
    python3 -m evaluation.run_eval --system workflow --writer llm   # same decisions, LLM writes the text

Each run also writes evaluation/results/<system>[_<area>][_<split>].json with the summary and
one row per scenario per run (use --no-save to skip). Numbers are explained in metrics.py.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

from evaluation.metrics import price, summarize
from evaluation.world.scoring import score
from evaluation.world.sim_server import SimServer
from evaluation.world.world import load_all

RESULTS_DIR = Path(__file__).resolve().parent / "results"


class _Tagged:
    """Gives the workflow's LLM writer a cache tag per run, so 3 runs make 3 sets of replies."""

    def __init__(self, llm, tag):
        self.llm, self.tag = llm, tag

    def chat(self, messages, tools=None, cache_tag=""):
        return self.llm.chat(messages, tools, cache_tag=self.tag)


def actions_for(system, scenario, k, llm, writer="template", text_log=None):
    """The system's actions on one scenario, and its agent runs (empty for non-loop systems).

    writer="llm" (workflow only): the decisions are the same, but each warning and reason is
    written by the LLM writer (with its number check and template fallback), as in the real jobs.
    Its log is appended to text_log."""
    if system == "rule":
        from evaluation.baselines import rule_script
        return rule_script.run(scenario), []
    if system == "single":
        from evaluation.baselines import single_llm_call
        return single_llm_call.run(scenario, llm, cache_tag=f"single-r{k}"), []
    server = SimServer(scenario)
    if system == "workflow":
        from app.workflow.server_review import solve as solve_workflow
        if writer == "llm":
            from app.workflow.writer import LLMWriter
            w = LLMWriter(_Tagged(llm, f"workflow-r{k}"))
            solve_workflow(server, scenario, write=w)
            if text_log is not None:
                text_log.extend(w.log)
        else:
            solve_workflow(server, scenario)
        return server.actions, []
    from app.agent.agent import solve
    solve(server, scenario, llm=llm, cache_tag=f"r{k}")
    return server.actions, server.agent_results


def run_scenario(system, scenario, k, llm, writer="template"):
    """Score one scenario once and record what it cost."""
    first_call = len(llm.calls) if llm else 0
    texts: list[dict] = []
    start = time.perf_counter()
    actions, agent_runs = actions_for(system, scenario, k, llm, writer, texts)
    seconds = time.perf_counter() - start
    calls = llm.calls[first_call:] if llm else []
    result = score(actions, scenario)
    return result, {
        "scenario": scenario["id"],
        "run": k,
        "passed": result["passed"],
        "violations": len(result["violations"]),
        "seconds": round(seconds, 3),
        "llm_calls": len(calls),
        "cached_calls": sum(c["cached"] for c in calls),
        "prompt_tokens": sum(c["prompt_tokens"] for c in calls),
        "completion_tokens": sum(c["completion_tokens"] for c in calls),
        "steps": [a["steps"] for a in agent_runs],
        "stopped": [a["stopped"] for a in agent_runs],
        "tool_calls": [sum(t["kind"] == "tool" for t in a["trace"]) for a in agent_runs],
        "actions": actions,
        "texts_llm": sum(t["source"] == "llm" for t in texts),        # written by the model and kept
        "texts_template": sum(t["source"] != "llm" for t in texts),   # model failed a check: template
    }


def evaluate(system, runs, area=None, llm=None, split=None, writer="template"):
    scenarios = load_all(area, split)
    passes, reasons, rows = defaultdict(int), defaultdict(list), []
    for k in range(1, runs + 1):
        for s in scenarios:
            r, row = run_scenario(system, s, k, llm, writer)
            rows.append(row)
            passes[s["id"]] += r["passed"]
            if not r["passed"]:
                reasons[s["id"]].append(
                    f"missing={r['missing']} extra={r['unexpected']} violations={r['violations']}")
    model = llm.model if llm else None
    summary = summarize(rows, runs, price(model) if model else {"input": 0.0, "output": 0.0})
    return {"system": system, "writer": writer if system == "workflow" else None,
            "model": model, "area": area, "split": split,
            "runs": runs, "n": len(scenarios), "totals": summary["passed_per_run"],
            "violations": summary["safety_violations"], "passes": dict(passes),
            "reasons": dict(reasons), "summary": summary, "rows": rows}


def save(res) -> Path:
    system = res["system"] + ("-llm" if res.get("writer") == "llm" else "")
    name = "_".join(p for p in (system, res["area"], res["split"]) if p)
    path = RESULTS_DIR / f"{name}.json"
    RESULTS_DIR.mkdir(exist_ok=True)
    path.write_text(json.dumps(res, indent=1, default=str) + "\n")
    return path


def print_report(res):
    runs, s = res["runs"], res["summary"]
    print(f"{res['system']}: per-run totals {res['totals']} of {res['n']}")
    print("safety violations:", res["violations"])
    print("passed all runs:", sum(v == runs for v in res["passes"].values()))
    for sid in sorted(res["passes"]):
        if res["passes"][sid] < runs:
            print(f"  {sid} {res['passes'][sid]}/{runs}  {res['reasons'][sid][0]}")
    print()
    print(f"pass rate {s['pass_rate']:.1%} (stdev {s['pass_rate_stdev']:.1%} across runs), "
          f"pass@{runs} {s['pass_at_k']:.1%}, pass^{runs} {s['pass_hat_k']:.1%}")
    if s["flaky_scenarios"]:
        print("flaky (right in some runs only):", ", ".join(s["flaky_scenarios"]))
    print(f"LLM calls {s['llm_calls']} ({s['cached_calls']} from cache), "
          f"tokens {s['prompt_tokens']} in / {s['completion_tokens']} out, cost ${s['cost_usd']:.4f}")
    if s["cost_per_success_usd"] is not None:
        print(f"cost per scenario ${s['cost_per_scenario_usd']:.5f}, "
              f"per correct decision ${s['cost_per_success_usd']:.5f}")
    print(f"seconds per scenario: mean {s['seconds_mean']}, p95 {s['seconds_p95']}")
    if res.get("writer") == "llm":
        kept = sum(r["texts_llm"] for r in res["rows"])
        fell = sum(r["texts_template"] for r in res["rows"])
        print(f"texts written: {kept} by the LLM, {fell} fell back to the template (failed a check or the model was down)")
    if s["loop_runs"]:
        print(f"agent runs {s['loop_runs']}: mean steps {s['steps_mean']}, "
              f"mean tool calls {s['tool_calls_mean']}, hit max steps {s['max_steps_rate']:.1%}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--system", choices=["rule", "single", "agent", "workflow"], required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--area", default=None)
    parser.add_argument("--split", choices=["tune", "heldout"], default=None,
                        help="tune while developing; run heldout only for the final numbers")
    parser.add_argument("--writer", choices=["template", "llm"], default="template",
                        help="workflow only: who writes the text. The decisions are the same either way")
    parser.add_argument("--no-save", action="store_true", help="don't write evaluation/results/")
    args = parser.parse_args()
    if args.writer == "llm" and args.system != "workflow":
        parser.error("--writer llm only applies to --system workflow")

    uses_model = args.system in ("single", "agent") or args.writer == "llm"
    runs = args.runs if uses_model else 1  # no model: every run gives the same result
    llm = None
    if uses_model:
        from app.agent.llm import LLM
        llm = LLM()
    res = evaluate(args.system, runs, args.area, llm, args.split, args.writer)
    print_report(res)
    if not args.no_save:
        print("saved", save(res))


if __name__ == "__main__":
    main()