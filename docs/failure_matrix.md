## Failure Matrix

What happens when something ComputeWise depends on fails. Every row has a test that injects the
failure and checks the result, so the "what happens" column is observed, not assumed.

| # | Failure | What happens | Retries | What the user sees | Test |
|---|---|---|---|---|---|
| 1 | RunPod down when a student launches a pod | Nothing is created or recorded | The student launches again later; it works | "RunPod can't be reached right now. Try again shortly." | `test_failure_matrix.py` |
| 2 | RunPod down when a pod is stopped | The pod stays recorded as running, nothing is half-changed | Stop again later; it works | The same message | `test_failure_matrix.py` |
| 3 | **Launch times out after RunPod created the pod** (the reply is lost) | ComputeWise looks the pod up on RunPod by its name and records it | None needed | The pod appears as starting, as usual | `test_failure_matrix.py` |
| 4 | **The reply AND the lookup right after are lost** | Nothing recorded yet; the pod runs on RunPod | The student launches again: the pod is found and recorded, **no second pod is created** | First: "RunPod didn't answer, so we can't tell whether your pod started… launching again is safe". Then the pod in his list | `test_failure_matrix.py` |
| 5 | Two launches in the same team at the same moment | A per-team lock: the second waits and sees the first pod in the budget check | None | The second is refused if the money only covers one | `test_pod_races.py` |
| 6 | A pod was deleted on RunPod directly | Recorded as terminated | None | The pod shows as terminated | `test_pods.py` |
| 7 | The 5-minute sync stops running | After 15 minutes the numbers count as stale; new pod launches and starts are refused | The next sync clears it | A red banner: "The automatic sync last ran … Spend and budget figures may be out of date." Stopping still works | `test_sync_health.py`, `test_pods.py` |
| 8 | A provider is down during the sync | That account is skipped, the others are synced | The next sync, 5 minutes later | Nothing; the dashboard shows the last sync time | `test_sync.py` |
| 9 | Two syncs overlap | A database lock: the second is skipped | The next scheduled sync | Nothing | `test_sync.py` |
| 10 | A read fails during the daily review (provider down, bad or stale data) | No decision is made for that team | The next daily run | No warning or proposal based on bad data | `test_team_review.py`, tool-failure scenarios |
| 11 | The LLM is down while the review writes its messages | Each message uses the fixed template; the review finishes | None needed | A plain-template warning instead of the LLM's wording | `test_jobs_review.py` |
| 12 | The LLM is down when a professor asks the chat | Nothing is read or changed | Ask again later | "The analyst is not available right now" (503) | `test_ask.py` |

### One failure end to end, then a harder variant

**Rows 1–2, RunPod is down.** The outage is switched on in the mock provider. A launch answers 503
with a clear message, and nothing is recorded: no pod row, no audit entry, no pod on RunPod. A stop
answers 503 and leaves the pod recorded as running. Once RunPod is back, the same requests work.

**Rows 3–4, the timeout follows a successful launch.** This is the dangerous one. RunPod creates the
pod and starts charging, but the reply never arrives. Before the fix, ComputeWise recorded nothing
and told the student RunPod was unavailable. He launched again, and a second pod started. The
first one was then invisible: no budget check, no watchdog stop at 100%, not on any dashboard.

Every pod is named after its team and student (`cw-<team>-<student>`). Any pod on the account
with that name that ComputeWise has no record of must be one whose reply was lost. So a launch
first looks for such a pod and records it instead of creating a new one, and does the same right
after a lost reply. The test covers the hardest version, where the lookup right after also fails:
the student is told the launch could not be confirmed, he launches again, the pod is adopted,
RunPod still has exactly one pod, and it appears in his list. The audit entry marks it
`adopted: true`.

### What is left

- **A lost pod is only found when the same student launches again.** If he never does, it keeps
  running unseen. The sync could also adopt untracked `cw-` pods; it does not yet.
- **OpenRouter keys have the same risk.** A key created on OpenRouter whose reply is lost is not
  recorded, and the student never sees it. It cannot spend past the limit it was created with, but
  it is not tracked either. The same lookup by name would fix it.
- **The fix trusts the name.** A pod renamed by hand on RunPod is not recognised.
