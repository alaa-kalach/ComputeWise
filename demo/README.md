# Demo scenarios (B9)

Four scenarios, each under 3 minutes. Run them on the deployed app.
Open three browser windows (or profiles): **Department admin**, **Professor**, **Student**.

Before the demo:
- [ ] Supabase project is awake (open the dashboard the day before).
- [ ] The team used in scenario 1 has a small budget (e.g. $2) and almost no spend.
- [ ] A student in that team has an OpenRouter key.
- [ ] For scenario 2, a pod is running and has been idle for a while.
- [ ] `API` and `JOB_SECRET` are set in the terminal:
      `export API=https://<backend>.vercel.app` and `export JOB_SECRET=...`

---

## 1. A budget running out live (~2 min)

Shows: spend is synced, 80% warning, 100% hard stop with no approval, top-up reopens.

| Time | Who | Action | What the audience sees |
|---|---|---|---|
| 0:00 | Professor | Show the team card: budget $2, spent ~$0 | Balance and limit |
| 0:15 | Student | Use the OpenRouter key (a few requests) until ~$1.70 is spent | — |
| 0:40 | Dept admin | Click **Sync now** | Spend appears in the ledger |
| 0:50 | Professor | Refresh | Team is past 80%: warning shown |
| 1:05 | Student | Spend the rest | — |
| 1:20 | Dept admin | **Sync now** | Key capped at 100% (no approval needed); any pod in the team is stopped |
| 1:35 | Student | Try the key again | Refused by OpenRouter |
| 1:45 | Professor | **Top up** $2 with a reason | Team reopens; key limit raised at the next sync |

Point to say: hard limits never wait for a human; a top-up is an adjustment entry, the ledger is never edited.

---
## 2. The agent proposes, a human decides (~2 min)

Shows: the agent finds an issue, explains it with evidence, and only a professor can act on it.

**Option A, real idle pod (team decides; about $4).** At least 24 hours before the demo, Sara
launches the cheapest GPU (e.g. RTX A4000, about $0.17/h) in FYP Team 1 and leaves it unused.
The sync records its GPU use every 5 minutes, so after 24 h it counts as idle. Give Sara enough
budget first (her own limit in FYP Team 1 about $5 above what she has spent).

**Option B, no pod.** Run the agent and show whatever it proposes or warns about; Karim
rejects a proposal with a note.

| # | Who | Action | What the audience sees |
|---|---|---|---|
| 1 | Presenter | Run the agent for FYP Team 1 (command below) | The agent's summary and the tools it used |
| 2 | Karim | Refresh → Alerts | Escalation card: ISSUE / EVIDENCE / PROPOSED ACTION / IF IGNORED |
| 3 | Karim | A: **Approve** → the real pod stops. B: **Reject** with a note | Pod stopped and audited, or the proposal closed with the note |

```bash
JOB_SECRET=$(grep '^JOB_SECRET=' .env | cut -d= -f2-)
curl -X POST https://compute-wise.vercel.app/jobs/agent \
  -H "X-Job-Secret: $JOB_SECRET" -H "Content-Type: application/json" \
  -d '{"team_id": "717c723b-dfc8-5efa-b218-61981b5d3519"}'
```

This runs the **workflow** by default (fixed rules decide, the LLM only writes the text). To show the agent instead, set `REVIEW_MODE=agent` in the backend `.env` and restart it.

After the demo: **Terminate** every test pod (a stopped pod still pays for its disk).

Say: the agent never acts by itself; approving re-checks the professor's permission first.

---
## 3. Rollover (~1.5 min)

Shows: unused budget carries into the next month, capped (D2), and the job is safe to run twice.

| Time | Who | Action | What the audience sees |
|---|---|---|---|
| 0:00 | Professor | Show a team: $50/month, part unused in November | November balance |
| 0:20 | Presenter | Run the rollover job (command below) or show that the 1st-of-month schedule already ran | `rollover_entries`, `allocation_entries` |
| 0:40 | Professor | Refresh: December balance = $50 + leftover (capped at $50) | Rollover entry in the ledger |
| 1:00 | Presenter | Run it again | Nothing added (`skipped` / 0 entries) |

```bash
curl -X POST "$API/jobs/rollover" -H "X-Job-Secret: $JOB_SECRET"
```

Backup if the live data isn't ready: `cd backend && pytest -v tests/jobs/test_rollover.py`
(shows "$50 unused in month 1 is $100 in month 2" and "running it twice adds nothing").

---
## 4. Ask the analyst, and a pod left stopped for weeks (~3 min)

Shows: a professor gets answers from the real numbers (read-only), and a forgotten stopped pod is
warned about, then proposed for deletion. Nothing is deleted until the professor approves.

**Part A: the chat (live, about 1.5 min).** Sign in as the professor (Karim), open **Ask analyst**
and click the three examples one after another:

| # | Question (click the example) | What the audience sees |
|---|---|---|
| 1 | Who stopped pods in my teams this month, and why? | Which pod was stopped, by whom, and the reason, from the audit trail |
| 2 | Which of my teams is running low, and why? | FYP Team 2 past 80%, with what is left |
| 3 | What top-ups did I make last month, and why? | Says that none were made (a monthly allocation is not a top-up) |

Under each answer the chat names the tools it looked at. Point to say: it can only read; if you ask it
to change something, it gives the steps instead of doing it. The department admin's chat has its own
three examples (spend per professor, who is near the ceiling, which accounts pay the most).

**Part B: the long-stopped pod (about 1.5 min).** A stopped pod keeps its disk, and the disk is
billed. Each sync checks every stopped pod:

| Stopped for | What happens |
|---|---|
| 23 days | The team is told, naming the student: start the pod and save your files from `/workspace` |
| 30 days | The professor gets a proposal to delete the pod. Approve = the pod is terminated. Reject = nothing happens and it is not asked again |

It is rule-based on purpose: whether someone's files may be deleted must not depend on a model.
We cannot wait 23 days on stage, so show it the same way as scenario 3, with the test that moves the clock:

```bash
cd backend && pytest -v tests/jobs/test_stale_pods.py
```

It shows: nothing before 23 days, one warning at 23 days, one deletion proposal at 30 days, a pod that
was started again is not deleted, and another professor cannot approve it.

Say: only a person terminates a pod (D3); the watchdog only stops.

---
## What changed in the last week (fixes 1 to 5)

Each one is one sentence to say, with the decision that records it in `docs/decisions.md`.

1. **Pods stop 5 minutes early (D4).** The sync only runs every 5 minutes, so waiting for 100% let pods
   overrun. Pods now stop when less than 5 minutes of them is left, and the team is told.
2. **Launch check counts running pods (D16).** A new pod can't be paid with money a running pod is about
   to spend, and two launches at the same moment can't both pass.
3. **Stale sync (D23).** If no sync finished in 15 minutes, the department and professor pages show a red
   banner, and pod launches and starts are refused. It appears on its own whenever 15 minutes pass without a sync, and goes away after the next **Sync now**.
4. **Key split (D22).** Past 80% of a team's budget, what is left is shared equally between its live
   OpenRouter keys, so one key can't spend it all.
5. **Account balances.** Every hour the system reads the real balance of each department account and warns
   the department if the budgets handed out are bigger than the money. The balance is shown in the
   department's Credentials section.

