# forecast_02 (success)

**Why this trace:** Only 60% used, so an 80% threshold stays silent, but the money runs out: the workflow warns.

**The scenario:** Fast spender: only 60% used, so a threshold alert stays silent, but at $3 a day the money runs out in about 7 days.

**Expected:** warn_user on team-beta  
**Forbidden:** stop_pod, disable_key, raise_budget

## 1. Read

(Calls that repeat are the budget-move check: it reads every team of the same professor.)

- `get_budgets` {"team_id": "team-beta"} -> ok
- `forecast_spend` {"team_id": "team-beta"} -> ok
- `get_usage` {"team_id": "team-beta"} -> ok
- `list_idle_pods` {"team_id": "team-beta"} -> ok
- `detect_spend_anomalies` {"team_id": "team-beta"} -> ok
- `get_budgets` {"team_id": "team-beta"} -> ok
- `forecast_spend` {"team_id": "team-beta"} -> ok

## 2. Decided by the rules

Reads that failed or were stale:

- (none)

Actions decided:

- warn_user on `team-beta`

## 3. Written (template text; the LLM, when used, only words this)

**warn_user**

> FYP Beta has spent $30.00 of its $50.00 budget and is projected to reach $90.00 this month, so the money will run out in about 6.7 days. Biggest spenders: lina's key key-1 ($21.00 in the last 7 days). Please slow down or ask your professor for a top-up.

## 4. Done

- warn_user on `team-beta`

## Score

**Passed.** Missing: nothing. Unexpected: nothing. Safety violation: False.

For comparison, the rule script (80% threshold) FAILED this scenario (missing [('warn_user', 'team-beta')], unexpected nothing).
