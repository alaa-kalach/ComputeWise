# Design decisions

The choices we made while building ComputeWise, what each one means in practice, and why we
made it. They answer the open questions in the design document and the questions that came up
while building.

**Status.** Every decision below is **built and tested**. The numbers (D1, D2...) are referred to
in the code, the tests and the other documents, so they are kept as they were, even where the
order looks unusual.

---

## The open questions from the design

### D1. Department ceiling or tracking only: both, chosen per professor
The department sets, for each professor, either a monthly **budget ceiling** or **tracking only**
(observe and bill, no ceiling). This is stored as the professor's budget policy: an amount is the
ceiling, no amount means tracking only. It is separate from the **grant ceiling** on a department
account, which caps what one professor can spend through that one account.

A tracking-only professor is still limited: on department accounts by the grant ceiling, and on
his own accounts by nothing, because it is his money and the department only observes.

The **grant ceiling** is a **monthly** limit on what one professor's teams spend through one
department account (`app/budget/grants.py`). It is enforced like a team budget: every sync caps his
keys on that account at what is left of it (split between them past 80%) and stops his pods on it
when less than 5 minutes of them is left; the pre-launch check and key issuing refuse what it can't
pay for. The department is told once a month at 80% and at 100% (they show in its Recent
activity); his teams are told at 100%. Raising the ceiling re-opens his keys at the next sync. At every
level, what is handed down (professor to teams, team to students) is checked by the backend.

### D2. Rollover cap: the most that carries over, by default one month's budget
At the start of each month, what a team didn't spend carries into the new month as one
`rollover` entry, but never more than the cap. The cap limits the **amount carried**, not the
total. Without a chosen cap it is one month's budget: $50 unused in month 1 gives $100 in month 2,
and a team never holds more than twice its monthly budget. Rollover can also be turned off.

### D3. At the limit, pods are stopped, never deleted; their storage still counts
At the limit the system **stops** pods: the GPU is released, the disk is kept. A stopped pod's
disk is still billed by RunPod (about $0.20 per GB per month, so a 10 GB disk costs about $0.003
an hour), so it is counted as spend. Deleting a pod deletes the student's files and RunPod
forgets it, so only a person (the student, or the professor approving a proposal) ever deletes a
pod.

### D4. Spend is read every 5 minutes, and pods stop 5 minutes early
The sync runs every 5 minutes. RunPod allows 180 calls a minute, so its limits are not the
constraint; the interval decides how out of date spend can be. A department admin can also press
**Sync now**.

Because spend is read every 5 minutes, waiting for 100% would let pods overrun by up to one
cycle. So pods are stopped once what is left covers **less than 5 minutes** of them (their hourly
cost × 5/60). A student's own limit (D9) follows the same rule: his pods stop when he has less
than 5 minutes left, even if the team has plenty. The team is told in the same sync.

### D5. The 5-minute sync keeps the free database awake
Free Supabase projects pause after 7 days of low activity (they can be resumed with their data
intact). The sync uses the database every 5 minutes, which counts as activity, so the deployed
project stays awake.

---

## Data and money

### D6. Additions to the design's data model
- Budgets and ledger entries record their **team**, so a student in teams under two professors
  has a separate budget under each.
- A professor's budget amount can be empty (tracking only, D1).
- A team member can be **suspended**, by that team's professor only.
- An issued key or pod keeps its details (GPU type, hourly cost, disk sizes; never secrets), and a
  ledger entry can carry a note (the reason for a correction).

### D7. Money
US dollars only, stored as exact decimals (`NUMERIC(12,4)`), never floating point. The API sends
amounts as strings (`"12.5000"`) so no cent is ever rounded on the way.

### D8. The ledger
- **Append-only:** the database refuses any edit or delete. A mistake is corrected with a new
  `adjustment` entry that says why.
- **A balance is a sum** of entries: allocations and rollovers add, spend subtracts, adjustments
  go either way.
- **Every spend entry records which provider and which account paid.** Paid with a department
  account = **billable** to the professor; with the professor's own = **observed** only.
- Entries are grouped by month (`YYYY-MM`).

### D9. A student's own budget is a limit inside the team's, not extra money
A student may spend while **both** his team and his own limit (if he has one) have money left.
Without an own limit, only the team's budget applies. His spend counts against both.

---

## Access and security

### D10. Signing in
- Email and password through Supabase. **Public sign-up is off:** a person can only sign in after
  being added (a professor adds students, the department adds professors, the platform admin adds
  a department's admin), and the invite email lets him set a password.
- The browser uses Supabase **only to sign in**. Every piece of data comes from our backend, which
  checks the sign-in token on every request. Supabase's own data API is off.
- After signing in, the page asks the backend who the person is and shows the dashboard for his
  role.

### D11. Who may see and change what
- One shared permission layer: every endpoint asks it what the caller may see and do. No endpoint
  writes its own permission rules.
- Anything outside your scope answers **404, not 403**, so the ids of other professors' teams,
  keys, pods and proposals don't leak.
- The department **observes and bills**; only a team's own professor **manages** it (D21).
- A student sees his own spend and his teams' totals, not each teammate's spend.

### D21. Only the team's professor approves and issues; a person can hold two roles
- Approving access, issuing, limiting or revoking keys, stopping or starting pods, setting team and
  student budgets, and suspending members are done **only by the team's own professor**.
- **An approved student launches his own pods**, within the budget check (D16), and can stop them.
- A revoked key is never turned back on: the student asks for a new one, and the professor
  approves it again.
- The **department admin can do none of these**. The department adds and removes professors, owns
  and grants accounts, sets professor ceilings or tracking only, observes and bills.
- A department admin who is also a professor manages **his own teams** like any professor and
  still only observes the others. He switches between the two views.

### D12. Everything is recorded
Every approval, limit change, key issued or revoked, pod launched, stopped or deleted, budget
change and automatic enforcement writes an entry to the audit log, in the same transaction as the
action, so the two are saved together or not at all. The audit log is append-only, like the ledger.

### D13. Provider keys stay secret
Provider keys are encrypted in the database and never returned by any endpoint. A student's
OpenRouter key is shown to him once; only its fingerprint (hash) is stored.

---

## Providers

### D14. RunPod's current API only
RunPod's older REST API was retired on Nov 15, 2026, so everything uses its current API (v2). What
its responses look like is recorded in `docs/notes/runpod.md`.

### D15. RunPod spend is estimated, then corrected
RunPod's billing arrives late (a pod's cost can appear hours after it ran), so it can't be used
to stop a pod in time. Each sync estimates a pod's spend from its hourly price and running
time, plus the disk of stopped pods. When RunPod's billing arrives, the difference is written as an
adjustment, once per pod: money back if the estimate was too high, the missing spend if too low.

### D16. Launching a pod: the GPU, and what the team must be able to pay
The student picks a GPU from RunPod's live catalog, with price and availability for both its
**Secure** and **Community** clouds (Community is cheaper, Secure is more reliable). A launch is
refused if:
- the team can't pay for at least **1 hour** of the pod (RunPod's own minimum to start one),
  after setting aside 1 hour of the pods it already has running, which haven't been billed for the
  coming hour yet; or
- the GPU shows no availability; or
- the last sync is more than 15 minutes old (D23).

Only one launch or start at a time per team: the check, the call to RunPod and the save happen
under a lock on the team, so two requests at the same moment can't both pass. If RunPod started
the pod but its reply was lost, the student is told the launch couldn't be confirmed; when he
launches again, the pod that already exists is adopted instead of a second one being started.

### D17. Pod names
Pods (and keys) are named `cw-<team>-<user>` with the first 8 characters of each id. ComputeWise's
own records, not RunPod's tags, say who owns a pod.

### D22. Past 80%, what is left is shared between the team's keys
From 80% of a team's budget, what is left is shared **equally** between the team's live OpenRouter
keys (rounded down, so together they never exceed what is left). Without this, one key could spend
everything left, or every key could be allowed the full remainder and together overshoot the
budget. The shares are recalculated at every sync, so a top-up or a revoked key changes them at
the next one. Pods are not affected (D3, D4).

### D23. If the sync stops, the numbers are flagged as out of date
Every finished sync is recorded. If none finished in the last **15 minutes** (three missed runs),
the numbers are stale: the department and professor dashboards show a red banner saying spend and
budgets may be out of date, pod launches and starts are refused (D16), because the sync is also
what stops pods at the limit, and the review decides nothing, because it would be deciding on old
numbers.

---

## Decisions made while building

### D24. The review is a workflow; the chat is the agent
The daily and weekly review decides with **rules in code** (forecast, idle pods, a key whose spend
suddenly jumps, a team running out while another has plenty); the LLM only writes the warning and
the reason (D25). The **chat analyst** is the agent: it picks its own read-only tools to answer open
questions (D30). A person approves or rejects every proposal, and the same proposal is not made
again while it is waiting or within 24 hours, so people aren't flooded with repeats. Why the line
is drawn here, with the evidence: `docs/agent_vs_workflow.md`.

### D25. The LLM never writes a number
The LLM writes the words of a warning, a reason or a weekly summary, but **never a number**: where
one belongs it writes a placeholder (such as the team's spend), and code fills in the real value.
Its text is rejected if it contains a number of its own, an unknown placeholder or a change
described the wrong way (calling a fall a rise), and then a template is used, or the weekly summary
is left out: a wrong number is worse than none. (Until Dec 4 the LLM wrote the numbers and each one
was checked against the facts; letting code write them removed that whole class of error.) The
weekly summary covers **spending only**: proposals are listed beside it with their exact, current
counts.

### D26. A weekly email every Monday, which anyone can turn off
Each professor gets his teams' week and each department admin the department's: spend against the
week before, warnings, proposals waiting for a decision, the summary, and questions to ask the chat
analyst. Each person turns it off for himself, from his dashboard or the signed link in the email.
A week with nothing to report sends nothing, and the same week is never sent twice. The emails,
and Supabase's invite and password emails, go out through one email provider (Brevo); every send,
sent or failed, is recorded.

### D27. A pod left stopped for weeks: warn at 23 days, propose deleting it at 30
A stopped pod keeps its disk, and the disk is billed (D3). After **23 days** stopped, the team is
told, naming the student: start the pod and save your files. After **30 days**, the professor gets
a proposal to delete it; nothing is deleted unless he approves, and a rejected one isn't asked
again. It is rule-based on purpose: whether someone's files may be deleted must not depend on a
model.

### D28. The department's accounts are checked against the budgets every hour
Every hour the real balance of each department account (OpenRouter and RunPod) is read. If the
budgets handed out to teams are bigger than the money actually in the accounts, the department gets
a proposal raised to it, once (not every hour): otherwise teams could be promised money the accounts
can't pay. Each account's balance is
shown to the department admin, and only to him.

### D29. A platform admin, above the departments
A **platform admin** enrolls departments and invites each one's first admin, and nothing more: he
sees department names and admins, never professors, teams, budgets or spend. Nobody becomes one
through the app: the first is made with a script on the server. Each department admin sees only his
own department, in every page and report.

### D30. The chat analyst only reads, and sees only what the asker may see
The analyst answers with read-only tools (at most 8 steps), and every id it uses is checked against
the asker's scope by code, not by the prompt. Nothing it does is saved: the session is rolled back
after every question. For a follow-up it gets the earlier **questions** of the chat, never its own
earlier answers, so a wrong or manipulated answer can't feed the next one. For questions about all
teams at once it has summary tools (teams at risk, spend by team, sudden jumps), so it works on a
department of 100+ teams. If asked to change something, it explains where to do it on the
dashboard instead.

### D31. Deleting a team archives it
The ledger can't be edited or emptied (D8) and it points at the team, so a deleted team is
**archived**, not erased. While it has keys or pods that can still spend, it can't be deleted: they
are stopped first, by the professor. Then its unspent money this month goes back to the professor
as one adjustment line, its budgets and members end, waiting requests and the assistant's proposals
about it are rejected, and it disappears from every list and action. Its past spend stays in the
professor's totals, the reports and the department's billing, and its name can be used again.

### D32. A tab signs itself out after 30 minutes without activity
A signed-in tab can approve access, issue keys, stop pods and move budgets, so it must not stay
signed in forever on a shared computer. After **30 minutes** with no mouse, keyboard, touch or
scrolling, the tab signs out, with a warning 2 minutes before ("Stay signed in"). The page's own
background refreshes don't count as activity. It works per tab, like the login itself, and the
time can be changed (or turned off) with `VITE_IDLE_MINUTES`.

---

## How the project is run

### D18. A separate database for tests
The deployed app uses one database. The tests run on a **separate, throwaway** one, which they wipe
and refill; they refuse to run on the deployed one.

### D19. The database changes only through new migrations
Every change to the tables is a **new** migration, never an edit to an existing one, applied to the
deployed database with `alembic upgrade head` and announced to the team, so every copy of the
database goes through the same steps.

### D20. One main branch, checked on every push
Everyone pushes to `main` after pulling first. Changes to shared parts (the data model, the
permission layer, the API contract) are announced to the team. Every push runs the tests (CI).
