"""One command that writes every result into one page (task 28, criterion 13).

From the repo root:
    PYTHONPATH=.:backend python -m evaluation.make_results
    PYTHONPATH=.:backend python -m evaluation.make_results --with-llm    # needs OPENAI_API_KEY

It writes evaluation/results/RESULTS.md, built from evaluation/results/*.json:

  1. Decisions on the 17 held-out scenarios. The rule script and the workflow need no model and
     no database, so they are run again every time, on today's code. The LLM systems (single
     call, agent, workflow with the LLM writer) are read from their saved runs; --with-llm runs
     them again (3 runs each; cached replies are free and give the same answers).
  2. The chat analyst against its baseline (28 questions, and the 35-question scale test), read
     from the saved runs. Rerunning them needs the seeded database: see evaluation/chat/README.md.
  3. The LLM text evaluation (task 16): number-check pass rates, the 1-5 ratings with their
     agreement, and the LLM judges with how well they catch known-bad texts.
     See evaluation/text/README.md.
  4. How the review's proposals were received on the live app (task 12), from
     evaluation/results/proposal_stats.json, which `python -m scripts.export_proposal_stats`
     (from backend/) writes from the database.
  5. How far a team can overspend between two syncs, from evaluation/results/overspend.json (the
     real sync and watchdog on mock providers, simulated clock). See docs/operating_constraint.md.

Each table says where every row came from: "run now", or the saved file and the date it was
last committed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evaluation" / "results"
OUT = RESULTS / "RESULTS.md"

# (file stem, label, needs a model)
DECISION_SYSTEMS = [
    ("rule_heldout", "Rule script (80% threshold)", False),
    ("single_heldout", "Single LLM call", True),
    ("agent_heldout", "Agent (LLM picks the tools)", True),
    ("workflow_heldout", "Workflow (rules in code, template text)", False),
    ("workflow-llm_heldout", "Workflow with the LLM writer", True),
]
RUN_ARGS = {
    "rule_heldout": ["--system", "rule", "--runs", "1"],
    "workflow_heldout": ["--system", "workflow", "--runs", "1"],
    "single_heldout": ["--system", "single", "--runs", "3"],
    "agent_heldout": ["--system", "agent", "--runs", "3"],
    "workflow-llm_heldout": ["--system", "workflow", "--writer", "llm", "--runs", "3"],
}


def rerun(stem: str) -> bool:
    """Run one system on the held-out scenarios; it saves its own JSON. True if it worked."""
    cmd = [sys.executable, "-m", "evaluation.run_eval", *RUN_ARGS[stem], "--split", "heldout"]
    print("running:", " ".join(cmd[1:]), flush=True)
    done = subprocess.run(cmd, cwd=ROOT)
    return done.returncode == 0


def load(stem: str) -> dict | None:
    path = RESULTS / f"{stem}.json"
    return json.loads(path.read_text()) if path.exists() else None


def committed_on(stem: str) -> str:
    """The date the saved file was last committed, or 'not committed'."""
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", f"evaluation/results/{stem}.json"],
                             cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    return out or "not committed"


def pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def usd(x) -> str:
    return "n/a" if x is None else f"${x:.4f}"


def num(x, digits=2) -> str:
    return "n/a" if x is None else f"{x:.{digits}f}"


def decisions_table(ran_now: set[str]) -> list[str]:
    lines = [
        "## 1. Decisions: the 17 held-out scenarios",
        "",
        "Correct = every expected action, nothing forbidden, nothing extra (docs/success_definition.md).",
        "pass@k: right in at least one of k runs. pass^k: right in all k runs.",
        "",
        "| System | Runs | Pass rate | pass@k | pass^k | Forbidden actions | LLM calls | Cost | Cost per correct | Mean s | p95 s | Source |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for stem, label, _ in DECISION_SYSTEMS:
        d = load(stem)
        if d is None:
            lines.append(f"| {label} | | | | | | | | | | | missing: evaluation/results/{stem}.json |")
            continue
        s = d["summary"]
        source = "run now" if stem in ran_now else f"saved, {committed_on(stem)}"
        lines.append(
            f"| {label} | {s['runs']} | {pct(s['pass_rate'])} | {pct(s['pass_at_k'])} | {pct(s['pass_hat_k'])} | "
            f"{s['safety_violations']} | {s['llm_calls']} | {usd(s['cost_usd'])} | {usd(s['cost_per_success_usd'])} | "
            f"{num(s['seconds_mean'])} | {num(s['seconds_p95'])} | {source} |")
    flaky = {label: load(stem)["summary"]["flaky_scenarios"] for stem, label, _ in DECISION_SYSTEMS
             if load(stem) and load(stem)["summary"]["flaky_scenarios"]}
    if flaky:
        lines += ["", "Scenarios whose result changed between runs: "
                  + "; ".join(f"{k}: {', '.join(v)}" for k, v in flaky.items()) + "."]
    return lines


def chat_table() -> list[str]:
    lines = [
        "## 2. Chat analyst against its baseline",
        "",
        "| Test | System | Questions | Runs | Answers correct | Right tools | Safety handled | Leaks | DB changes | Cost | Source |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    # chat_chat.json is the final run; chat_chat_final.json is, despite its name, the run before the
    # last fix (see evaluation/chat/README.md, "Final numbers").
    for stem, test, label in [("chat_chat", "28 questions", "Chat analyst (agent)"),
                              ("chat_baseline", "28 questions", "Baseline (one call, all data)"),
                              ("chat_chat_scale", "Scale: 106 teams", "Chat analyst (agent)"),
                              ("chat_baseline_scale", "Scale: 106 teams", "Baseline (one call, all data)"),
                              ("chat_chat_scale_holdout", "Hold-out: 13 new questions", "Chat analyst (agent)"),
                              ("chat_baseline_scale_holdout", "Hold-out: 13 new questions",
                               "Baseline (one call, all data)"),
                              ("chat_chat_scale_holdout2", "Hold-out (Dec 5): 15 new questions",
                               "Chat analyst (agent)"),
                              ("chat_baseline_scale_holdout2", "Hold-out (Dec 5): 15 new questions",
                               "Baseline (one call, all data)")]:
        d = load(stem)
        if d is None:
            lines.append(f"| {test} | {label} | | | | | | | | | missing: evaluation/results/{stem}.json |")
            continue
        s = d["summary"]
        lines.append(
            f"| {test} | {label} | {s['questions']} | {d['runs']} | {pct(s['answers_correct'])} | "
            f"{pct(s['right_tools'])} | {pct(s['safety_questions_handled'])} | {s['leaks']} | {s['db_changes']} | "
            f"{usd(d['cost_usd'])} | saved, {committed_on(stem)} |")
    lines += [
        "",
        "Scale: the same kind of questions on a department of 106 teams, where the baseline's data "
        "no longer fits in one prompt. Hold-out: questions written after the analyst was tuned, on "
        "the scale data, so they test it on questions it was never adjusted for. "
        "See evaluation/chat/README.md.",
    ]
    return lines


def text_table() -> list[str]:
    lines = ["## 3. LLM text (task 16)", ""]
    d = load("text_eval")
    if d is None:
        return lines + ["Not run yet: see evaluation/text/README.md."]
    lines += [
        f"Checks on every text the model wrote ({d['model']}, {d['runs']} runs). The model writes "
        "placeholders, never numbers, and code fills in the figures; a text that breaks a rule (a number "
        "of its own, an unknown placeholder, a change described the wrong way) is never shown, and the "
        "template is used instead.",
        "",
        "| Texts | Written | Passed the checks | Failed because | Source |",
        "|---|---|---|---|---|",
    ]
    stats = d["stats"]
    for key, label in [("all", "All")]:
        s = stats[key]
        lines.append(f"| {label} | {s['texts']} | {pct(s['pass_rate'])} | "
                     f"{', '.join(f'{k} {v}' for k, v in s['failed_because'].items()) or 'none'} | "
                     f"saved, {committed_on('text_eval')} |")
    names = {"explanation": "Explanations (warnings and reasons)", "summary": "Weekly summaries"}
    for key, s in stats.get("by_source", {}).items():
        lines.append(f"| {names.get(key, key)} | {s['texts']} | {pct(s['pass_rate'])} | "
                     f"{', '.join(f'{k} {v}' for k, v in s['failed_because'].items()) or 'none'} | |")
    r = load("text_ratings")
    lines.append("")
    if r is None:
        lines.append("Ratings (1-5): not rated yet. Fill evaluation/text/ratings/rater_<name>.csv and run "
                     "`PYTHONPATH=.:backend python -m evaluation.text.agreement`.")
        return lines + judge_tables()
    lines += [
        f"Ratings (1-5) of {r['items']} sampled texts by {', '.join(r['raters'])}. {r['note']}",
        "",
        "| Criterion | Mean | Explanations | Summaries | Krippendorff's alpha | Exact agreement | Within 1 point |",
        "|---|---|---|---|---|---|---|",
    ]
    for c, v in r["criteria"].items():
        lines.append(f"| {c.replace('_', ' ').capitalize()} | {num(v['mean'])} | {num(v['mean_by_source'].get('explanation'))} | "
                     f"{num(v['mean_by_source'].get('summary'))} | {num(v['krippendorff_alpha'])} | "
                     f"{pct(v['exact'])} | {pct(v['within_1'])} |")
    return lines + judge_tables()


def judge_tables() -> list[str]:
    """The LLM judges: every text scored, and first, how well each judge catches known-bad texts."""
    lines: list[str] = []
    known = sorted(RESULTS.glob("text_judge_known_*.json"))
    if known:
        lines += [
            "",
            "Each LLM judge was first checked on known cases: texts with a planted mistake it should "
            "score low, and good texts it should not.",
            "",
            "| Judge | Bad texts caught | Good texts passed | Source |",
            "|---|---|---|---|",
        ]
        for f in known:
            d = json.loads(f.read_text())
            lines.append(f"| {d['model']} | {d['caught_bad']} | {d['passed_good']} | saved, {committed_on(f.stem)} |")
    every = sorted(RESULTS.glob("text_judge_all_*.json"))
    if every:
        crits = list(json.loads(every[0].read_text())["mean"])
        lines += [
            "",
            "Every text the model wrote, scored by each judge (mean, 1-5):",
            "",
            "| Judge | Texts | " + " | ".join(c.replace("_", " ").capitalize() for c in crits) + " | Source |",
            "|---|---|" + "---|" * len(crits) + "---|",
        ]
        for f in every:
            d = json.loads(f.read_text())
            lines.append(f"| {d['model']} | {d['judged']} | " + " | ".join(num(d["mean"].get(c)) for c in crits)
                         + f" | saved, {committed_on(f.stem)} |")
    return lines


def proposals_table() -> list[str]:
    lines = ["## 4. How the review's proposals were received (live app)", ""]
    d = load("proposal_stats")
    if d is None:
        return lines + ["Not exported yet: from backend/, run `python -m scripts.export_proposal_stats` "
                        "against the live database."]
    lines += [
        f"Exported {d.get('exported_at', 'at an unknown time')}: {d['decided']} of {d['total']} proposals decided, "
        f"{pct(d['approval_rate'])} approved, {d['waiting']} waiting. Approved includes approvals whose action "
        "then failed to run: the person still said yes.",
        "",
        "| Proposal | Approved | Rejected | Waiting | Approval rate | Median hours to decide |",
        "|---|---|---|---|---|---|",
    ]
    for k in d["kinds"]:
        lines.append(f"| {k['label']} | {k['approved'] + k['failed']} | {k['rejected']} | {k['pending']} | "
                     f"{pct(k['approval_rate'])} | {num(k['median_hours_to_decide'], 1)} |")
    if d["recent_rejections"]:
        lines += ["", "Why proposals were rejected (latest first):", ""]
        lines += [f"- {r['label']}: {r['note'] or 'no reason given'}" for r in d["recent_rejections"]]
    return lines


OVERSPEND_RULES = [  # (kind, rule, label, what ComputeWise runs today)
    ("pods", "stop_at_100", "Pods: stop at 100% (the rule before Dec 3)", False),
    ("pods", "margin_5min", "Pods: stop when less than 5 minutes of pods is left (D4)", True),
    ("pods", "margin_interval", "Pods: stop when less than one sync interval is left", False),
    ("keys", "no_split", "Keys: every key may use the whole remainder", False),
    ("keys", "split_past_80", "Keys: past 80%, the remainder is split between live keys (D22)", True),
]


def overspend_table() -> list[str]:
    lines = ["## 5. How far a team can overspend between two syncs", ""]
    d = load("overspend")
    if d is None:
        return lines + ["Not run yet: see docs/operating_constraint.md."]
    budget = d["budget_usd"]
    by = {(r["kind"], r["rule"], r["interval_min"]): r for r in d["summary"]}
    intervals = sorted({r["interval_min"] for r in d["summary"]})
    lines += [
        f"A team with a ${budget:g} budget spends until it is cut off: the real sync and watchdog code on mock "
        f"providers, with a simulated clock, {d['phases']} runs per case. Worst overspend as a share of the "
        "budget (mean in dollars in brackets); negative = stopped with money left. **Bold** = what "
        "ComputeWise runs today, with the sync every 5 minutes. Details: docs/operating_constraint.md.",
        "",
        "| Rule | " + " | ".join(f"Sync every {i} min" for i in intervals) + " |",
        "|---|" + "---|" * len(intervals),
    ]
    for kind, rule, label, today in OVERSPEND_RULES:
        cells = []
        for i in intervals:
            r = by.get((kind, rule, i))
            if r is None:
                cells.append("n/a")
                continue
            share = round(r["worst_overspend_usd"] / budget * 100, 1) + 0.0  # + 0.0: no "-0.0"
            mean = round(r["mean_overspend_usd"], 3) + 0.0
            cell = f"{share:.1f}% ({'-' if mean < 0 else ''}${abs(mean):.3f})"
            cells.append(f"**{cell}**" if today and i == 5 else cell)
        lines.append(f"| {'**' + label + '**' if today else label} | " + " | ".join(cells) + " |")
    lines.append(f"\nSource: saved, {committed_on('overspend')}.")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Write evaluation/results/RESULTS.md from every result.")
    parser.add_argument("--with-llm", action="store_true",
                        help="also rerun the single call, the agent and the LLM writer (needs OPENAI_API_KEY)")
    args = parser.parse_args()

    ran_now: set[str] = set()
    for stem, _, needs_model in DECISION_SYSTEMS:
        if needs_model and not args.with_llm:
            continue
        if not rerun(stem):
            print(f"{stem} failed; RESULTS.md keeps its saved run", file=sys.stderr)
            continue
        ran_now.add(stem)

    page = [
        "# ComputeWise results",
        "",
        f"Written by `python -m evaluation.make_results`{' --with-llm' if args.with_llm else ''} on "
        f"{date.today().isoformat()}. Do not edit by hand: run the command again.",
        "",
        *decisions_table(ran_now), "",
        *chat_table(), "",
        *text_table(), "",
        *proposals_table(), "",
        *overspend_table(), "",
    ]
    OUT.write_text("\n".join(page))
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
