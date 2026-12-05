# ComputeWise

A budgeting and access-control layer for lab compute on OpenRouter and RunPod.
Departments observe and bill, professors assign budgets and approve access, and students get
keys or GPU pods within their team's budget. Hard limits are plain code; a review workflow
proposes actions a person approves; a read-only chat analyst (the agent) answers questions.

## Live app

| | Address |
|---|---|
| The app | **https://compute-wise-front.vercel.app** |
| The API (interactive docs at `/docs`) | https://compute-wise.vercel.app |

Public sign-up is off: an account is made by inviting someone (see "First people" under
[Deploy](#3-deploy)). To look around without an account, run the frontend on mock data
([section 1](#1-try-it-in-two-minutes-no-backend-no-accounts)).

## What it does

| Role | Can |
|---|---|
| **Student** | Request access to a team; get an OpenRouter key (shown once) or launch a GPU pod; see, for each of his teams and its professor, what he and the team have left |
| **Professor** | Create, rename and delete teams, and add students; set each team's monthly budget (and a student's own limit inside it); approve access; revoke keys, stop pods, top up a team; add his own provider accounts and choose, for each platform, his own or a department account granted to him; decide the review's proposals; get a weekly email |
| **Department admin** | Add professors and give each a ceiling or track only; add the department's provider accounts; see spend per professor, billable vs paid by the professor; download the monthly billing report; get a weekly email. Approves and issues nothing |
| **Platform admin** | Enroll, rename or delete (if empty) a department; invite, re-invite or remove its admins. Sees no department's data |

Professors and department admins can also ask the chat analyst questions about what they are
allowed to see.

Start here:

| To understand | Read |
|---|---|
| Who it is for and what it saves | [docs/user_case.md](docs/user_case.md) |
| How the parts fit, and a user's route through a task | [docs/architecture.md](docs/architecture.md) |
| Where code decides and where the model decides | [docs/agent_vs_workflow.md](docs/agent_vs_workflow.md) |
| What counts as success | [docs/success_definition.md](docs/success_definition.md) |
| The results | [evaluation/results/RESULTS.md](evaluation/results/RESULTS.md) |
| How far a team can overspend between two syncs | [docs/operating_constraint.md](docs/operating_constraint.md) |
| Security and failures | [docs/threat_model.md](docs/threat_model.md), [docs/failure_matrix.md](docs/failure_matrix.md) |
| The API | [docs/contract/openapi.yaml](docs/contract/openapi.yaml), [docs/tool_contracts.md](docs/tool_contracts.md) |
| Design decisions | [docs/decisions.md](docs/decisions.md) |

## Stack

React + Vite (frontend) · FastAPI (backend) · Supabase: Postgres, Auth, pg_cron · Vercel
(both apps) · OpenAI gpt-4o-mini (text and chat) · Brevo SMTP (email) · Fernet encryption for
provider secrets.

## How it works

**Money is a ledger.** Every budget, rollover, top-up and spend is a row in an append-only
ledger; a balance is a sum. Nothing is ever edited, and every action is in the audit log.

**Spend is read every 5 minutes.** The sync reads each key's usage from OpenRouter and estimates
each pod's cost from its hourly price (RunPod's billing arrives late; the difference is corrected
later). Then plain code enforces the limits, without asking anyone:

| When a team (or a student's own limit) reaches | What happens |
|---|---|
| 80% | The team is warned; what is left is split between its live keys |
| Less than 5 minutes of its pods left | Its pods are stopped |
| 100% | Its keys are capped; it stays closed until a top-up or the next month |
| A pod launch it can't pay 1 hour of | The launch is refused |

On the 1st of the month, what a team didn't spend carries over, up to a cap (default: one month's
budget). If the last sync is more than 15 minutes old, pod launches and the review wait for it.

**The review proposes, a person decides.** Every day each team, and every Monday each professor,
is reviewed by a workflow: rules in code (forecast, idle pods, a key whose spend suddenly jumps, a
team running out while another has plenty) decide whether to warn or what to propose. The LLM only
writes the warning and the four-line reason, and it never writes a number itself: it leaves
placeholders that code fills in with the real figures. If its text breaks a rule (a number of its
own, an unknown placeholder, a change described the wrong way), a template is used instead. Proposals (stop a pod, disable a key, move
budget, raise to the department) wait for the professor or the department to approve or reject,
with the evidence on the card.

**The agent answers questions.** The chat analyst picks its own read-only tools to answer open
questions ("which team will run out first?"). It sees only what the person asking may see, and it
cannot change anything.

**Every Monday, an email.** Each professor gets his teams' week and each department admin the
department's: spend against the week before, warnings, proposals waiting for a decision, and a short
summary written by the LLM (spending only, its numbers filled in by code). Anyone can turn it off from the
dashboard or the link in the email.

## 1. Try it in two minutes (no backend, no accounts)

The frontend can answer every call from built-in mock data, a copy of the seed:

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173, then pick a person to sign in as
```

`VITE_USE_MOCKS` is `true` when unset, so this needs no `.env`. The people you can sign in as
are the seed's ([backend/scripts/seed.py](backend/scripts/seed.py)):

| Sign in as | To see |
|---|---|
| Dana Haddad | The department: professors, accounts, billing, the weekly report |
| Prof. Karim Nassar | A professor with a $400 ceiling: FYP Team 1 ($50, with last month's rollover) and FYP Team 2 (past 80%) |
| Prof. Rania Khoury | A professor tracked only, using her own OpenRouter account and the department's RunPod |
| Sara Mansour | A student in two professors' teams, with a separate budget in each |
| Omar Itani · Lina Saleh · Jad Fares | A student with a running pod · in a team almost out · with a request waiting |
| Nadim Saleh | The platform admin |
| Dana Haddad (admin and professor) | The view switch for someone with two roles |

## 2. Run it locally, for real

Needs **Python 3.12+**, **Node 20+**, and a Postgres database (a free Supabase project, or local
Postgres for development).

```bash
cp .env.example .env              # then fill it in: every setting is explained in the file
```

**Backend** (from `backend/`):

```bash
pip install -e ".[dev]"
alembic upgrade head              # creates every table
python -m scripts.seed            # demo department, professors, teams, budgets
uvicorn app.main:app --reload     # http://localhost:8000, docs at /docs
```

**Frontend** (from `frontend/`), with `VITE_USE_MOCKS=false` in `.env`:

```bash
npm ci
npm run dev
```

The settings that matter most:

| Setting | What it does |
|---|---|
| `ADAPTER_MODE` | `mock` (default): no real keys or pods, no money. `real`: real OpenRouter keys and RunPod pods, paid from the department's accounts |
| `REVIEW_MODE` | `workflow` (default): rules in code decide, the LLM only writes text. `agent`: the old agent decides, kept for comparison |
| `OPENAI_API_KEY` | The LLM text (warnings, weekly summary) and the chat analyst. Without it, the template text is used and the chat is off |
| `SMTP_*`, `EMAIL_FROM` | Outgoing email. Without them, nothing is sent. Check with `python -m scripts.send_test_email you@example.edu` |
| `APP_URL` | The frontend's address: invite and unsubscribe links point here |

## 3. Deploy

The deployed app runs on two Vercel projects and one Supabase project.

**Supabase**
1. Run the migrations against it: `alembic upgrade head` from `backend/`, with `DATABASE_URL`
   pointing at it. Then `python -m scripts.seed` for the demo data, or leave it empty.
2. Authentication → URL Configuration: **Site URL** = the frontend's address; add it to
   **Redirect URLs** too.
3. Authentication → Emails → SMTP settings: the same SMTP account as the backend (we use Brevo),
   so invites and password resets aren't limited by Supabase's test sender.
4. SQL editor: store the backend's address and `JOB_SECRET` in Vault, then run
   [supabase/cron.sql](supabase/cron.sql) (the steps are at the top of that file). It schedules
   the sync (every 5 minutes), the monthly rollover, the daily and weekly reviews and the Monday
   emails.

Ours run at https://compute-wise-front.vercel.app (frontend) and https://compute-wise.vercel.app
(backend); use your own addresses in place of these below.

**Vercel, backend** (root `backend/`, served by `api/index.py`): set `DATABASE_URL`, `FERNET_KEY`,
`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `APP_URL`, `CORS_ORIGINS`, `JOB_SECRET`,
`OPENAI_API_KEY`, `ADAPTER_MODE`, and the `SMTP_*` / `EMAIL_*` settings.

**Vercel, frontend** (root `frontend/`): set `VITE_USE_MOCKS=false`, `VITE_SUPABASE_URL`,
`VITE_SUPABASE_PUBLISHABLE_KEY` and `VITE_API_URL`, and optionally `VITE_IDLE_MINUTES` (a tab signs
itself out after this many minutes without activity: 30 if unset, 0 = never). They are read at
build time: redeploy after changing them.

**First people.** Make the first platform admin from `backend/`:
`python -m scripts.platform_admin you@example.edu --name "Your Name"`. He gets an invite, enrolls a
department and invites its admin from his page; the department admin adds professors, who add
their students. Public sign-up is off.

**Going live with real money.** Set `ADAPTER_MODE=real`, then the department admin adds the
department's OpenRouter management key and RunPod key under Department accounts (a professor can
also add his own under Your accounts). From then on every key and pod spends real credit.

## 4. Tests

```bash
cd backend && pytest -q                         # needs TEST_DATABASE_URL (below)
cd frontend && npm run typecheck && npm test
```

The backend tests need a **separate, throwaway** Postgres in `TEST_DATABASE_URL`. They drop and
recreate its schema and load the seed, so never point it at a shared database (the setup refuses
if it equals `DATABASE_URL`). A local one is enough:
`docker run -e POSTGRES_PASSWORD=postgres -p 5432:5432 postgres:16` and
`TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres`.

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs both on every push and pull request.

## 5. Results: one command

From the repo root:

```bash
PYTHONPATH=.:backend python -m evaluation.make_results              # macOS / Linux
$env:PYTHONPATH=".;backend"; python -m evaluation.make_results      # Windows PowerShell
```

It writes [evaluation/results/RESULTS.md](evaluation/results/RESULTS.md): the decisions of all
five systems on the 17 held-out scenarios, the chat analyst against its baseline, the LLM
text evaluation, how the review's proposals were received on the live app, and how far a team
can overspend between two syncs. The rule script and the workflow need no model and no database, so they are
run again every time; the LLM results are read from their saved runs. Add `--with-llm` to run
those again too (needs `OPENAI_API_KEY`; cached replies are free). How each evaluation works:
[evaluation/chat/README.md](evaluation/chat/README.md), [evaluation/text/README.md](evaluation/text/README.md).

## 6. When something doesn't work

| What you see | Usually |
|---|---|
| "The invite email couldn't be sent" when adding someone | `SUPABASE_SERVICE_ROLE_KEY` is missing or wrong on the backend; its log says `Supabase invite returned 401` |
| The invite link opens a page that doesn't load | Supabase's Site URL or Redirect URLs, or `APP_URL`, don't point at the frontend |
| "This link has expired or was already used" | The link is single-use: use "Forgot password?" on the sign-in page |
| The password works but the app signs you straight out | The person was never added to ComputeWise: public sign-up is off |
| No weekly or test email arrives | Run `python -m scripts.send_test_email you@example.edu`; it says what is wrong. Check the spam folder, and `email_log` for the error |
| The weekly summary is missing | The week had no spend, the model was down, or its text broke a rule: see `weekly_summaries.why` |
| A banner says the automatic sync has stopped; pod launches refused | The 5-minute sync isn't running: check `cron.job_run_details` in Supabase (see the end of `cron.sql`) |
| A job answers 401 | The job secret in Supabase Vault differs from `JOB_SECRET` on the backend |
| The chat says the analyst is not available | `OPENAI_API_KEY` is missing or wrong on the backend |
| A student's key is refused by OpenRouter | His team or his own limit is used up: a top-up reopens it at the next sync |

## 7. Version

Releases are tagged in git. The version handed in is **`v1.0.0`**:

```bash
git checkout v1.0.0
```

## Layout

| Folder | What lives there |
|---|---|
| `backend/app/core/` | Settings, database, login, scoping, encryption, the audit log |
| `backend/app/access/` | Departments, professors, teams, access requests, credentials, keys and pods |
| `backend/app/budget/` | Ledger, budget policies, rollover, top-ups |
| `backend/app/adapters/` | The provider interface, OpenRouter, RunPod and the mocks |
| `backend/app/jobs/` | Sync, watchdog, rollover, review job endpoints |
| `backend/app/workflow/` | The review: rules in code, the LLM writer, and the placeholders code fills with the numbers |
| `backend/app/analyst/` | The chat analyst (the agent) and its read-only tools |
| `backend/app/agent/` | The tools, and the old agent kept for comparison |
| `backend/app/insight/` | Escalations, notifications, reports, weekly summaries |
| `backend/app/email/` | Email sending and its log, the weekly emails, opt-out and unsubscribe |
| `backend/alembic/` | Database migrations |
| `backend/scripts/` | Seed data, the first platform admin, the test email, provider probes |
| `frontend/src/` | The dashboards, one per role |
| `supabase/cron.sql` | The schedules |
| `evaluation/` | Scenarios, baselines, the simulated world, the chat and text evaluations, results |
| `docs/` | Design, decisions, contract, evaluation write-ups, traces |
| `demo/` | The demo scenarios |

## Team

Leen Itani · Nanar Lilas · Alaa Kalach. Course: Agentic Systems, AUB, Fall 2026.
