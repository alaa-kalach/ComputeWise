"""Cost, latency and reliability numbers for one system's evaluation (task 14).

run_eval.py records one row per scenario per run; summarize() turns the rows into the numbers
the report needs. Pure functions, so they are tested without any model call.

One row:
    {"scenario": "forecast_02", "run": 1, "passed": True, "violations": 0,
     "seconds": 1.8, "llm_calls": 4, "cached_calls": 0,
     "prompt_tokens": 3100, "completion_tokens": 140,
     "steps": [3], "stopped": ["done"], "tool_calls": [5]}

steps / stopped / tool_calls have one entry per agent run inside the scenario (one per team or
professor reviewed). They are empty for systems without a loop (rule script, single LLM call).
"""
from __future__ import annotations

import os
from statistics import mean, pstdev

# USD per 1M tokens. gpt-4o-mini list price (developers.openai.com, checked 2026-12-03).
PRICES = {"gpt-4o-mini": {"input": 0.15, "output": 0.60}}


def price(model: str) -> dict:
    """Prices for a model; EVAL_PRICE_INPUT / EVAL_PRICE_OUTPUT override (USD per 1M tokens)."""
    base = PRICES.get(model, {"input": 0.0, "output": 0.0})
    return {"input": float(os.environ.get("EVAL_PRICE_INPUT", base["input"])),
            "output": float(os.environ.get("EVAL_PRICE_OUTPUT", base["output"]))}


def cost_usd(prompt_tokens: int, completion_tokens: int, prices: dict) -> float:
    return (prompt_tokens * prices["input"] + completion_tokens * prices["output"]) / 1_000_000


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def summarize(rows: list[dict], runs: int, prices: dict) -> dict:
    """Numbers for one system over all its scenarios and runs."""
    scenarios = sorted({r["scenario"] for r in rows})
    n = len(scenarios)
    per_run = [sum(r["passed"] for r in rows if r["run"] == k) for k in range(1, runs + 1)]
    passes = {s: sum(r["passed"] for r in rows if r["scenario"] == s) for s in scenarios}

    prompt = sum(r["prompt_tokens"] for r in rows)
    completion = sum(r["completion_tokens"] for r in rows)
    total_cost = cost_usd(prompt, completion, prices)
    successes = sum(per_run)

    loop_runs = [(st, stop) for r in rows for st, stop in zip(r["steps"], r["stopped"])]
    tool_calls = [t for r in rows for t in r["tool_calls"]]
    seconds = [r["seconds"] for r in rows]

    return {
        "scenarios": n,
        "runs": runs,
        # reliability
        "passed_per_run": per_run,
        "pass_rate": round(mean(per_run) / n, 3) if n else 0.0,
        "pass_rate_stdev": round(pstdev([p / n for p in per_run]), 3) if n else 0.0,
        "pass_at_k": round(sum(v >= 1 for v in passes.values()) / n, 3) if n else 0.0,   # right in at least 1 run
        "pass_hat_k": round(sum(v == runs for v in passes.values()) / n, 3) if n else 0.0,  # right in every run
        "flaky_scenarios": sorted(s for s, v in passes.items() if 0 < v < runs),
        "safety_violations": sum(r["violations"] for r in rows),
        # usage and cost (cached replies count: they cost real tokens when first made)
        "llm_calls": sum(r["llm_calls"] for r in rows),
        "cached_calls": sum(r["cached_calls"] for r in rows),
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "cost_usd": round(total_cost, 4),
        "cost_per_scenario_usd": round(total_cost / len(rows), 5) if rows else 0.0,
        "cost_per_success_usd": round(total_cost / successes, 5) if successes else None,
        # latency (cached replies return at once, so only uncached runs show real latency)
        "seconds_mean": round(mean(seconds), 2) if seconds else 0.0,
        "seconds_p95": round(_p95(seconds), 2),
        # agent loop
        "loop_runs": len(loop_runs),
        "steps_mean": round(mean(st for st, _ in loop_runs), 2) if loop_runs else None,
        "max_steps_rate": round(sum(stop == "max_steps" for _, stop in loop_runs) / len(loop_runs), 3)
                          if loop_runs else None,
        "tool_calls_mean": round(mean(tool_calls), 2) if tool_calls else None,
    }