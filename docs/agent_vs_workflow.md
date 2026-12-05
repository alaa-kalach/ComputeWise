# Agent or workflow: where we drew the line, and why

**The rule we used.** If the right answer can be computed from numbers we already have, and a wrong
answer costs money or trust, **code decides** (a workflow) and the model only words the message.
If the question is open-ended, and the system can only read, **the model chooses its own tools**
(an agent).

## What is what in ComputeWise

| Job | Built as | Who decides | What the model does | Why |
|---|---|---|---|---|
| Hard limits (warn at 80%, stop pods near the end, cap keys at 100%, cut off revoked access) | Plain code (the watchdog) | Code | Nothing | It protects money. It must be exact and cannot wait for a person or a model |
| Daily team review and weekly professor review | **Workflow** (`app/workflow/`) | Rules in code | Writes the warning and the four-line reason; it writes placeholders, not numbers, and code fills in the figures; a template stands in if its text fails the check | The right answer comes from numbers: forecast, idle hours, spike, what a sibling team has left |
| Approving a proposal | A person | The professor or the department | Nothing | A judgment about someone's work or files |
| "Ask the analyst" chat | **Agent** (`app/analyst/`) | The model picks which tool to call | Chooses tools, writes the answer | The questions are open, so no fixed steps fit; it only reads, so a mistake cannot change anything |
| The old budget agent | Agent (`app/agent/`, `REVIEW_MODE=agent`) | The model | Everything | Kept as the evaluated comparison and as a safe fallback |

The workflow reads through the same eleven tools the agent uses (`docs/tool_contracts.md`). Only
who chooses the next step differs: our code or the model.

## The evidence: decisions

Same 17 held-out scenarios for all four systems, written before the rules were tuned. The model
systems ran 3 times (gpt-4o-mini). Source: `evaluation/results/*_heldout.json`. The
workflow row is the rerun of Dec 4 (afternoon) with today's rules and template text; its time and cost
come from the older run where the model wrote the text (see "What the evidence does not show").

| System | Right per run | Same result in all 3 runs? | Safety violations | Time per scenario | Cost per scenario |
|---|---|---|---|---|---|
| Rule script (80% threshold) | 4 of 17 (23.5%) | n/a | 0 | 0 s | $0 |
| Single model call | 8 to 10 of 17 (51.0%) | no | 0 | 1.2 s | $0.00013 |
| Agent (model picks tools) | 12 to 14 of 17 (74.5%) | no: 3 scenarios flip between runs | 0 | 13.6 s (6.4 steps) | $0.00218 |
| **Workflow** | **17 of 17** (rerun Dec 4 with today's code) | **yes: 17, 17, 17** | 0 | 1.4 s* | $0.00007* |

What the table says:

- The workflow got the most right, gives the same answer every time, is about 10 times faster and
  about 30 times cheaper than the agent (time and cost from the saved run with the model writing text). (Same answer every time is by design for the rules; the
  model only writes the words.)
- The agent is the least steady. In `blind_01`, `blind_02` and `blind_04` it was right in some runs
  and wrong in others. A scheduled review that sometimes forgets to propose disabling a leaking key
  is hard to trust.
- The agent misses budget moves between teams (`forecast_05`, `forecast_13`: 0 of 3 each). The rule
  that picks which team gives and how much is plain arithmetic; the model did not do it reliably.
- On `tool_failure_04` (every number 72 hours old) the agent still proposed stopping a pod from old
  data, in all 3 runs. The workflow decides nothing when the data is stale. This is the clearest
  case for code over judgment: "never act on old numbers" is a rule, and a rule does not forget.
- The single call and the rule script fail for the opposite reasons: no tools, so no evidence; or no
  judgment, so too many warnings and missed spikes.

## The evidence: the chat

The chat stays an agent because it has no fixed steps: "who stopped pods this month?" and "why did
FYP Team 2 spend so much?" need different tools. On the 28-question set (3 runs):

| | Chat (model picks tools) | Baseline (one call, all data pasted in) |
|---|---|---|
| Correct answers | 100% | 100% |
| Right tools called | 97.8% | not applicable |
| Unneeded calls per question | 0.15 | not applicable |
| Data leaks, database changes | 0, 0 | 0, 0 |

**These two are tied, so this set does not show the chat is better than the baseline.** The data
here is tiny, so one pasted call is enough. The chat's real advantages are that it reads only what it
needs and that its tools enforce who may see which team. We then ran a bigger department; see below.

**On a big department (106 teams, 35 questions, 3 runs) the picture changes, but not in the chat's favour
alone.**

| | Chat | Baseline |
|---|---|---|
| Correct, small seed (3 teams) | 100% | 97.1% |
| Correct, big seed (106 teams) | 74.3% | 68.6% |
| Dana's department-wide questions, big seed | 3 of 11 | 0 of 11 (11 did not fit in one call) |
| Karim's and Sara's questions, big seed | 100% | 100% |
| Tokens per question, big seed (in) | 9,711 | 2,714 (only the questions that fit; the rest needed about 162,000) |
| Data leaks, database changes | 0, 0 | 0, 0 |

The baseline's one-call design hits the model's 128,000-token limit, so it cannot answer any question that
needs the whole department. The chat keeps working on personal questions and answers some department-wide
ones, but 7 of Dana's 11 hit its 8-step limit because its tools read one team at a time, and it is wrong on two
more (`dept_03`, `scale_08`). So the scale test shows a limit of "paste everything" and a limit of the current
chat tools, not a clear chat win. Details and caveats: `evaluation/chat/README.md`.

**We then fixed the chat tools (Dec 4, after seeing the test questions) and ran the same 35 questions again.**

| Chat on the big seed (106 teams) | Before | After the summary tools |
|---|---|---|
| Correct | 74.3% | 100% |
| Dana's department-wide questions | 3 of 11 | 11 of 11 |
| Step-limit hits | 21 | 0 |
| Data leaks, database changes | 0, 0 | 0, 0 |

The new tools (`teams_at_risk`, `spend_by_team`, `spend_jumps`, `professor_budgets`) do the looping over all teams in
code, with the same rules as the per-team tools, so the model reads one short list instead of 106 teams. This is not a
blind result: we changed the chat after seeing these questions. Small seed: still 100%.

**A fresh test (13 new questions, not used to build the fix):** the chat scored **74.4%** and the baseline **15.4%** (27 of 39 runs did
not fit in one call). So the 100% above was partly tuning. The chat's misses were choosing no tool for a new question type, miscounting
34 professors as 66, and leaving one RunPod account out of a total. 0 data leaks and 0 database changes in both.

**Dec 5: fixed, then a second fresh test.** We fixed these misses in code (tools now give every count, total and
difference; the prompt was rewritten), so the 13 questions above were seen while fixing and are no longer blind. A new set
of 15 questions, written before any tuning and run once: the chat scored **86.7%** (39 of 45 runs, 92.3% right tools) and
the baseline **33.3%** (it answers every professor question and none of the department ones, whose data does not fit in
one call). 0 data leaks and 0 database changes in both. Details: `evaluation/chat/README.md`.

## How the boundary is kept in the code

- The model never decides anything in the workflow. `decide_team` and `decide_professor` are pure
  functions: the same facts give the same actions.
- Where the model writes, it never writes a number: it writes placeholders such as {forecast.spent_usd} and code fills in the values. Its raw text is rejected if it has a digit or number word of its own, an unknown placeholder, or a change described in the wrong direction. If
  it fails, or the model is down, a fixed template is used. The review never fails because of the
  model (`test_jobs_review.py`).
- Neither system can act. They can only warn or propose; a person approves, and the approval checks
  permissions again.
- The chat is read-only: its session is rolled back after every question, its tools check each id
  against the asker's scope, and only the user's earlier questions (never earlier answers from the
  browser) are passed on as context.

## What the evidence does not show

- **The held-out result of the workflow is not fully blind.** After the pull we ran the workflow once
  on all scenarios by mistake and saw that `tool_failure_04` failed, then fixed that one case (the
  stale-data rule). The other held-out scenarios were not changed after seeing them. Read the workflow's
  held-out result with that in mind.
- **The workflow file was replaced after an older run missed `blind_04`.** The first saved run
  (files dated Dec 4, 00:45) had the workflow missing `blind_04` in every run (a team that looks healthy
  at 38% used, but a busy pod started two days ago makes the money last under 4 days). We reran the
  held-out workflow on Dec 4 (afternoon) with today's code: 17 of 17, 0 safety violations, and saved it
  (`workflow_heldout.json`); we did not change any rule after reading that failure, and we did not find out
  which version made the first file. The saved result uses template text, so it has no model calls.
  *The time (1.4 s) and cost ($0.00007) are from the older run where the model wrote the text
  (`workflow-llm_heldout.json`); rerun `--system workflow-llm --split heldout` to refresh them.
- **Small and synthetic.** 17 held-out scenarios, written by us, one model (gpt-4o-mini). The rules
  were written after we read the tune scenarios, so they may be shaped to them.
- **Tool choice** can only be measured for the agent and the chat. The workflow has fixed steps and
  the single call has no tools.

## What would change my mind

- If scenarios with situations the rules cannot express made the agent beat the workflow, or the list
  of rules grew too long to keep correct, we would let the model propose, with the same gates, and keep
  the code for the hard limits.
- If a stronger model gave the same answer in every run on `blind_*`, `forecast_05` and
  `forecast_13`, and handled stale data every time, the cost gap would be the only argument left for
  the workflow, and we would compare again.
- If the chat's wrong answers or its reads grew with a bigger department, we would add tools that
  summarise before the model sees data, not more prompt rules (the prompt-only fixes were flaky in
  our own tests; code fixes held). **This happened in the scale test** (74.3% on 106 teams, 7 of Dana's 11
  questions out of steps): we then built department-level tools ("teams that will run out", "spend by team", "teams
  with a jump", "all professors' budgets"); the same questions scored 100% (not blind, see above). On fresh questions
  it then scored 74.4%, and after the Dec 5 fixes 86.7% on a second set run once.
