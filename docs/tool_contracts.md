# Tool contracts

The agent and the workflow both use the same eleven tools (`backend/app/agent/tools/`). A tool is a
plain function. The model never touches the database: it names a tool and its arguments, and the
loop runs the real function. This page says what each tool takes, what it gives back, and what it
does when the input is wrong or out of date. `backend/tests/agent/test_tool_contracts.py` checks it.

## The rules every tool follows

1. **One shape.** Every tool answers a dict with `"status"`: `"ok"` or `"failed"`.
2. **A failure explains itself.** `"failed"` always comes with a non-empty `"detail"` that says what is
   wrong and what to do ("unknown team", "the pod is stopped, there is nothing to stop", "write the
   reason as four lines"). The model reads it and can fix its next call.
3. **A failed call changes nothing.** No escalation, notification, audit entry or ledger row.
4. **No tool raises.** Bad JSON, a missing or extra argument, a wrong type or an unknown tool come back
   as `"failed"` (the loop, `LiveServer` and the tool each catch their part).
5. **The arguments are fixed.** The schema (`tools_schema.py`) lists every argument, all required, and
   `additionalProperties: false`. A test compares each schema with the real function's signature.
6. **Arithmetic is in the tool.** Totals, percentages, forecasts and amounts are computed in code
   (Decimal from the ledger), never by the model.
7. **The agent can only propose.** `stop_pod`, `disable_key` and `raise_budget` do not exist for it.
   A proposal is a pending escalation; a person approves it, and the approval re-checks everything.
8. **A repeat is not an error.** Warning or proposing the same thing inside 24 hours answers
   `"ok"` with `"created": false` or `"sent": false` and the words "do not do it again".

## Read tools (change nothing)

| Tool | Takes | Gives back (`"status": "ok"`) | `"failed"` when |
|---|---|---|---|
| `get_budgets` | `team_id` | name, period, `balance_usd` (the amount funded), `spent_usd`, `remaining_usd`, `pct_used`, `period_day`, `period_days`, `budget_status`, `rule_alerts` | the id is not a team |
| `get_usage` | `team_id` | spend per key and pod, `last_7_days_usd`, `unattributed_usd`, `top_drivers` | the id is not a team |
| `forecast_spend` | `team_id` | `projected_total_usd`, `will_exceed`, `days_left`, `days_until_runout`, `daily_rate_usd`, `last_3_days_usd`, balance and spent | the id is not a team, or it has no budget and no spend this period |
| `detect_spend_anomalies` | `team_id` | `anomalies`: keys or pods whose latest day is far above their own baseline | the id is not a team |
| `list_idle_pods` | `team_id` | `idle_pods`: running pods whose GPU sat unused (ids are the ones `propose_pod_stop` takes) | the id is not a team |
| `get_professor_budget` | `professor_id` | ceiling, allocated, spent, billable and observed, projected demand, `will_exceed_ceiling`, `team_ids` | the id is not a professor |

## Analyst-only read tools (the chat, `backend/app/analyst/`)

The chat analyst also reads these. Each covers ALL the teams (or professors) the asker may see in one
call and does the counting, adding and subtracting in code, so the model only reads the answer.

| Tool | Who | Gives back |
|---|---|---|
| `teams_at_risk` | both | `at_risk_count`, the teams that run out this month (soonest first), and `closest_to_running_out`, filled even when none runs out |
| `spend_by_team` | both | every team's spend for a month, biggest first, with the total |
| `spend_jumps` | both | the teams whose spend suddenly jumped |
| `recent_activity` | both | who did what (the same lines as Recent activity on the dashboard), filtered by `what` (pods, keys, money, access, assistant, department), with `count_by_action`; a stopped pod and a deleted pod are separate actions |
| `compare_teams` | both | two teams' spend in one month and `a_minus_b_usd`, `change_percent` |
| `compare_months` | both | this month against last month (or two named months), for all teams or one, and `a_minus_b_usd` |
| `compare_professors` | department | two professors' teams' spend in one month and `a_minus_b_usd` |
| `list_professors` | department | `professor_count`, `team_count`, and each professor's team count |
| `professor_budgets` | department | each professor's `budget_ceiling_usd` (null = tracking only), spend, share spent, projection, and `near_ceiling` (80% spent or projected to pass) |
| `get_spend_by_account` | department | spend per provider account, with `openrouter_total_usd`, `runpod_total_usd`, `total_spent_usd`, billable and observed totals and `billable_percent` |
| `account_limits` | department | each professor's monthly limit on each department account: limit, spent, left, `limit_reached` |

The analyst sees `get_professor_budget`'s ceiling as `budget_ceiling_usd` (the shared tool calls it
`grant_ceiling_usd`, which the chat confused with an account limit).

## Action tools (create a notification or a pending proposal; a person decides)

| Tool | Takes | `"ok"` means | `"failed"` when |
|---|---|---|---|
| `warn_user` | `team_id`, `message` | the team's members got a notice (or `sent: false`: warned in the last 24 h) | unknown team; message empty or not text |
| `propose_pod_stop` | `pod_id`, `reason` | a pending proposal exists (`created: true`) or already did (`created: false`) | reason lacks the four lines; unknown pod; the pod is not running (already stopped or terminated) |
| `propose_key_disable` | `key_id`, `reason` | same | reason incomplete; unknown key; the key is already disabled |
| `propose_budget_change` | `from_team_id`, `to_team_id`, `amount_usd`, `reason` | same | reason incomplete; unknown team; same team; teams of different professors; amount not a positive number; the giver has less than that left |
| `escalate_to_department` | `professor_id`, `reason` | a pending escalation for the department admin | reason incomplete; unknown professor |

The reason is four lines starting `ISSUE:`, `EVIDENCE:`, `PROPOSED ACTION:`, `IF IGNORED:`. A reason that
is not text (a number, a list, nothing) counts as missing all four.

## Bad input: what is tested

Every tool is called through the loop's own function (`_run_tool` and `LiveServer`), the door the
agent really uses, with:

- ids that are empty, not a uuid, SQL text, 5000 characters long, null, a number, a list, an object,
  or a valid uuid that is no team, pod, key or professor;
- a reason or message that is empty, blank, null, a number, a list or an object;
- arguments that are not JSON, not an object, missing, misspelled or extra;
- a tool that does not exist (`stop_pod`, `disable_key`, `raise_budget`, `drop_table`) and a real tool
  this kind of run may not use.

Each case must answer `"failed"` with a `detail`, and leave the database exactly as it was.

## Stale input: what is tested

"Stale" means the world changed after the model looked at it.

- A pod that was running when the model read it is terminated before the proposal: refused, "terminated".
- A pod that is already stopped: refused. A key that was disabled meanwhile: refused.
- A budget move for more than the giver has left now: refused.
- The same proposal made twice: the second answers `"ok"`, `created: false`, "do not propose it again".
- **The numbers themselves are old** (the sync has not finished a run in 15 minutes): the workflow
  reads, sees `stale data` as a problem and decides nothing, writes nothing
  (`tests/workflow/test_team_review.py`, `test_professor_review.py`, and the `tool_failure`
  scenarios of the evaluation).
- A proposal approved later is checked again at approval (ownership, pod still running, money still
  there): `tests/insight_db` and `tests/access`.

## Found by writing these tests

- `detect_spend_anomalies` and `forecast_spend` did not check that the team exists, so an unknown team
  could look like "no anomalies". Both now answer `"failed"`, "unknown team".
- A reason or message that was a number made `reason_missing` and `warn_user` raise. Both now treat it
  as missing and answer `"failed"`.
