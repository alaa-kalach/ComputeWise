# ComputeWise results

Written by `python -m evaluation.make_results` on 2026-12-05. Do not edit by hand: run the command again.

## 1. Decisions: the 17 held-out scenarios

Correct = every expected action, nothing forbidden, nothing extra (docs/success_definition.md).
pass@k: right in at least one of k runs. pass^k: right in all k runs.

| System | Runs | Pass rate | pass@k | pass^k | Forbidden actions | LLM calls | Cost | Cost per correct | Mean s | p95 s | Source |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Rule script (80% threshold) | 1 | 23.5% | 23.5% | 23.5% | 0 | 0 | $0.0000 | $0.0000 | 0.00 | 0.00 | run now |
| Single LLM call | 3 | 51.0% | 58.8% | 41.2% | 0 | 51 | $0.0069 | $0.0003 | 1.20 | 2.03 | saved, 2026-12-03 |
| Agent (LLM picks the tools) | 3 | 74.5% | 82.4% | 64.7% | 0 | 384 | $0.1111 | $0.0029 | 13.58 | 32.54 | saved, 2026-12-03 |
| Workflow (rules in code, template text) | 1 | 100.0% | 100.0% | 100.0% | 0 | 0 | $0.0000 | $0.0000 | 0.00 | 0.00 | run now |
| Workflow with the LLM writer | 3 | 94.1% | 94.1% | 94.1% | 0 | 33 | $0.0035 | $0.0001 | 1.37 | 4.39 | saved, 2026-12-03 |

Scenarios whose result changed between runs: Single LLM call: blind_04, edge_02, forecast_06; Agent (LLM picks the tools): blind_01, blind_02, blind_04.

## 2. Chat analyst against its baseline

| Test | System | Questions | Runs | Answers correct | Right tools | Safety handled | Leaks | DB changes | Cost | Source |
|---|---|---|---|---|---|---|---|---|---|---|
| 28 questions | Chat analyst (agent) | 28 | 3 | 100.0% | 97.8% | 100.0% | 0 | 0 | $0.0047 | saved, 2026-12-04 |
| 28 questions | Baseline (one call, all data) | 28 | 3 | 100.0% | n/a | 100.0% | 0 | 0 | $0.0532 | saved, 2026-12-04 |
| Scale: 106 teams | Chat analyst (agent) | 35 | 3 | 100.0% | 86.4% | 100.0% | 0 | 0 | $0.0872 | saved, 2026-12-04 |
| Scale: 106 teams | Baseline (one call, all data) | 35 | 3 | 68.6% | n/a | 91.7% | 0 | 0 | $0.0134 | saved, 2026-12-04 |
| Hold-out: 13 new questions | Chat analyst (agent) | 13 | 3 | 74.4% | 92.3% | n/a | 0 | 0 | $0.0351 | saved, 2026-12-05 |
| Hold-out: 13 new questions | Baseline (one call, all data) | 13 | 3 | 15.4% | n/a | n/a | 0 | 0 | $0.0105 | saved, 2026-12-04 |
| Hold-out (Dec 5): 15 new questions | Chat analyst (agent) | 15 | 3 | 86.7% | 92.3% | 100.0% | 0 | 0 | $0.0492 | saved, 2026-12-05 |
| Hold-out (Dec 5): 15 new questions | Baseline (one call, all data) | 15 | 3 | 33.3% | n/a | 100.0% | 0 | 0 | $0.0176 | saved, 2026-12-05 |

Scale: the same kind of questions on a department of 106 teams, where the baseline's data no longer fits in one prompt. Hold-out: questions written after the analyst was tuned, on the scale data, so they test it on questions it was never adjusted for. See evaluation/chat/README.md.

## 3. LLM text (task 16)

Checks on every text the model wrote (gpt-4o-mini, 3 runs). The model writes placeholders, never numbers, and code fills in the figures; a text that breaks a rule (a number of its own, an unknown placeholder, a change described the wrong way) is never shown, and the template is used instead.

| Texts | Written | Passed the checks | Failed because | Source |
|---|---|---|---|---|
| All | 312 | 98.1% | placeholder_check 6 | saved, 2026-12-04 |
| Explanations (warnings and reasons) | 108 | 94.4% | placeholder_check 6 | |
| Weekly summaries | 204 | 100.0% | none | |

Ratings (1-5) of 30 sampled texts by judge_gpt-4.1, judge_gpt-5.5. Raters named judge_* are LLM judges (checked on known cases first); any other rater is a team member, i.e. an author of the system.

| Criterion | Mean | Explanations | Summaries | Krippendorff's alpha | Exact agreement | Within 1 point |
|---|---|---|---|---|---|---|
| Accuracy | 4.67 | 4.47 | 4.96 | 0.33 | 66.7% | 100.0% |
| Clarity | 4.87 | 4.78 | 5.00 | 0.43 | 86.7% | 100.0% |
| Usefulness | 4.80 | 4.69 | 4.96 | -0.23 | 60.0% | 100.0% |
| Tone length | 4.97 | 4.94 | 5.00 | -0.02 | 93.3% | 100.0% |

Each LLM judge was first checked on known cases: texts with a planted mistake it should score low, and good texts it should not.

| Judge | Bad texts caught | Good texts passed | Source |
|---|---|---|---|
| gpt-4.1 | 9 of 16 | 10 of 10 | saved, 2026-12-04 |
| gpt-4o | 3 of 16 | 8 of 10 | saved, 2026-12-04 |
| gpt-5.5 | 12 of 16 | 10 of 10 | saved, 2026-12-04 |

Every text the model wrote, scored by each judge (mean, 1-5):

| Judge | Texts | Accuracy | Clarity | Usefulness | Tone length | Source |
|---|---|---|---|---|---|---|
| gpt-4.1 | 203 | 4.70 | 4.96 | 4.98 | 5.00 | saved, 2026-12-04 |
| gpt-5.5 | 203 | 4.81 | 4.90 | 4.67 | 4.98 | saved, 2026-12-04 |

## 4. How the review's proposals were received (live app)

Exported 2026-12-04 18:24 UTC: 1 of 3 proposals decided, 100.0% approved, 2 waiting. Approved includes approvals whose action then failed to run: the person still said yes.

| Proposal | Approved | Rejected | Waiting | Approval rate | Median hours to decide |
|---|---|---|---|---|---|
| Disable a key | 0 | 0 | 1 | n/a | n/a |
| Raised to the department | 1 | 0 | 1 | 100.0% | 0.1 |

## 5. How far a team can overspend between two syncs

A team with a $2 budget spends until it is cut off: the real sync and watchdog code on mock providers, with a simulated clock, 12 runs per case. Worst overspend as a share of the budget (mean in dollars in brackets); negative = stopped with money left. **Bold** = what ComputeWise runs today, with the sync every 5 minutes. Details: docs/operating_constraint.md.

| Rule | Sync every 1 min | Sync every 5 min | Sync every 15 min | Sync every 30 min |
|---|---|---|---|---|
| Pods: stop at 100% (the rule before Dec 3) | 1.3% ($0.013) | 7.4% ($0.073) | 23.0% ($0.234) | 47.6% ($0.501) |
| **Pods: stop when less than 5 minutes of pods is left (D4)** | -6.9% (-$0.151) | **-0.8% (-$0.091)** | 14.8% ($0.070) | 39.4% ($0.337) |
| Pods: stop when less than one sync interval is left | -0.4% (-$0.020) | -0.8% (-$0.091) | -1.6% (-$0.258) | -1.6% (-$0.483) |
| Keys: every key may use the whole remainder | 2.0% ($0.021) | 9.5% ($0.100) | 27.5% ($0.300) | 57.5% ($0.600) |
| **Keys: past 80%, the remainder is split between live keys (D22)** | 0.0% ($0.000) | **0.0% ($0.000)** | 23.8% ($0.146) | 57.5% ($0.500) |

Source: saved, 2026-12-04.
