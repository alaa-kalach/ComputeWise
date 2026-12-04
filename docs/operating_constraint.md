# Operating constraint: how far a team can overspend between two syncs

ComputeWise reads spend on a schedule (every 5 minutes, D4), not at every call. Between two
syncs a team keeps spending: RunPod has no per-pod cap at all, and an OpenRouter key can spend
up to the limit set at the last sync. So the question is how far past its budget a team can get,
and which setting decides it.

## How it was measured

`evaluation/overspend/run_overspend.py` runs the **real** sync and watchdog code
(`app/jobs/sync.py`, `app/jobs/watchdog.py`) against the mock providers, on a throwaway database,
with a simulated clock. One team with a **$2 budget** (like our real-provider test) spends until it is
cut off. Overspend = what the providers charged minus $2 (negative = money left unused).

- **Pods:** an A100 ($1.64/h) and two RTX A4000 ($0.17/h each), $1.98/h together (seed prices).
  RunPod's billing lag is on, so the sync estimates pod cost from the hourly price, as in production.
- **Keys:** three students spending $0.02 a minute each, at the same time.
- **Varied:** the sync interval (1, 5, 15, 30 minutes) and the rule that protects the budget.
- Each case runs at 12 phases (where the budget line falls between two sync ticks): mean and worst.
- Stopped-pod storage is set to $0, so only the overrun is counted.

```bash
cd backend
TEST_DATABASE_URL=<a throwaway Postgres> PYTHONPATH=.. python -m evaluation.overspend.run_overspend
```

Results: `evaluation/results/overspend.json` (240 runs). No model, no real provider, no cost. It is
deterministic: run on two machines on Dec 4, it gave identical numbers.

## Results

Worst overspend as a share of the $2 budget (mean in brackets). **Bold** = what ComputeWise runs today.

| Rule | Sync every 1 min | 5 min | 15 min | 30 min |
|---|---|---|---|---|
| Pods: stop at 100% (the rule before Dec 3) | 1.3% ($0.013) | 7.4% ($0.073) | 23.0% ($0.234) | 47.6% ($0.501) |
| **Pods: stop when less than 5 minutes of pods is left** (D4) | −6.9% (−$0.151) | **−0.8% (−$0.091)** | 14.8% ($0.070) | 39.4% ($0.337) |
| Pods: stop when less than one sync interval is left | −0.4% (−$0.020) | −0.8% (−$0.091) | −1.6% (−$0.258) | −1.6% (−$0.483) |
| Keys: every key may use the whole remainder | 2.0% ($0.021) | 9.5% ($0.100) | 27.5% ($0.300) | 57.5% ($0.600) |
| **Keys: past 80%, the remainder is split between live keys** (D22) | 0.0% ($0.000) | **0.0% ($0.000)** | 23.8% ($0.146) | 57.5% ($0.500) |

## What it shows

1. **With today's settings, no team went over its budget** in any of the 24 runs (12 for pods, 12 for keys).
   Pods stop with a little money left (worst case $0.016 under budget, $0.091 on average); keys end within
   $0.0002 of the budget.
2. **The two Dec 3 changes are what make that true.** At the same 5-minute sync, the old pod rule
   (stop at 100%) went up to 7.4% over, and keys without the split up to 9.5% over (three keys each
   spent the whole remainder before the next sync).
3. **The 5-minute margin only fits a 5-minute sync.** At 15 minutes the same rule lets a team go up to
   14.8% over. At 1 minute it stops pods far too early, leaving about $0.15 (7%) unused every time. A
   margin equal to the sync interval stays under budget at every interval, at the cost of money left
   unused: up to one interval of pods (about $0.48 on average at 30 minutes).
4. **The key split stops helping once the sync is slow.** At 15 minutes it only lowers the worst case
   from 27.5% to 23.8%, and at 30 minutes not at all: a team can go from under 80% to past 100% within one
   interval, before the split (which starts at 80%) takes effect.

## When this changes the recommendation

- **Keep the sync at 5 minutes or faster.** The protection depends on it; RunPod allows 180 calls a
  minute, so rate limits are not the reason to slow it down.
- **A stalled sync is the real risk.** If the sync stops, nothing stops pods that are already running,
  and the overspend grows with the length of the outage (the 15- and 30-minute rows are what a 15- or
  30-minute gap costs). After 15 minutes the sync-health check (D23) refuses new launches and shows a red
  banner, but it does not stop running pods. A faster alert to the department would shorten that gap.
- If the interval ever has to grow (for example a cheaper hosting plan), set the stop margin to the
  interval, and start the key split earlier than 80%.

## Limits

- Mock providers and a simulated clock: this measures our rules, not real provider bills. Real OpenRouter
  enforcement of a key's limit may itself lag a little.
- Fixed spend rates and one team. A spike that starts just after a sync is covered by the 12 phases, but a
  rate that jumps sharply mid-interval could do worse than these worst cases.
- Storage of stopped pods is excluded; in production it keeps counting as spend (D3).