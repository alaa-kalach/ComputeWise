# ComputeWise

A budgeting and access-control layer for lab compute on OpenRouter and RunPod.
Departments observe and bill, professors assign budgets and approve access, and students get
keys or GPU pods within their team's budget. Hard limits are plain code; a review workflow
proposes actions a person approves; a read-only chat analyst (the agent) answers questions.

Start here:

| To understand | Read |
|---|---|
| Who it is for and what it saves | [docs/user_case.md](docs/user_case.md) |
| How the parts fit, and a user's route through a task | [docs/architecture.md](docs/architecture.md) |
| Where code decides and where the model decides | [docs/agent_vs_workflow.md](docs/agent_vs_workflow.md) |
| What counts as success | [docs/success_definition.md](docs/success_definition.md) |
| The results | [evaluation/results/RESULTS.md](evaluation/results/RESULTS.md) |
| Security and failures | [docs/threat_model.md](docs/threat_model.md), [docs/failure_matrix.md](docs/failure_matrix.md) |
| The API | [docs/contract/openapi.yaml](docs/contract/openapi.yaml), [docs/tool_contracts.md](docs/tool_contracts.md) |
| Design decisions | [docs/decisions.md](docs/decisions.md) |

## Stack

React + Vite (frontend) · FastAPI (backend) · Supabase: Postgres, Auth, pg_cron · Vercel
(both apps) · OpenAI gpt-4o-mini (text and chat) · Brevo SMTP (email) · Fernet encryption for
provider secrets.

## 1. Try it in two minutes (no backend, no accounts)

The frontend can answer every call from built-in mock data, a copy of the seed:

```bash
cd frontend
npm ci
npm run dev        # http://localhost:5173, then pick a person to sign in as
```

`VITE_USE_MOCKS` is `true` when unset, so this needs no `.env`.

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

**Vercel, backend** (root `backend/`, served by `api/index.py`): set `DATABASE_URL`, `FERNET_KEY`,
`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `APP_URL`, `CORS_ORIGINS`, `JOB_SECRET`,
`OPENAI_API_KEY`, `ADAPTER_MODE`, and the `SMTP_*` / `EMAIL_*` settings.

**Vercel, frontend** (root `frontend/`): set `VITE_USE_MOCKS=false`, `VITE_SUPABASE_URL`,
`VITE_SUPABASE_PUBLISHABLE_KEY` and `VITE_API_URL`. They are read at build time: redeploy after
changing them.

**First people.** Make the first platform admin from `backend/`:
`python -m scripts.platform_admin you@example.edu --name "Your Name"`. He gets an invite, enrolls a
department and invites its admin from his page; the department admin adds professors, who add
their students. Public sign-up is off.

**Going live with real money.** Set `ADAPTER_MODE=real`, then the department admin adds the
department's OpenRouter management key and RunPod key in Credentials. From then on every key and
pod spends real credit.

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
five systems on the 17 held-out scenarios, the chat analyst against its baseline, and the LLM
text evaluation. The rule script and the workflow need no model and no database, so they are
run again every time; the LLM results are read from their saved runs. Add `--with-llm` to run
those again too (needs `OPENAI_API_KEY`; cached replies are free). How each evaluation works:
[evaluation/chat/README.md](evaluation/chat/README.md), [evaluation/text/README.md](evaluation/text/README.md).

## 6. Version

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
| `backend/app/workflow/` | The review: rules in code, the LLM writer and its number check |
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

## Rules

1. **Contract first.** `docs/contract/` and `backend/app/models/` change only through a PR the other two approve.
2. **Mocks first.** Build against `adapters/mock.py` and the seed data.
3. **One folder per slice.** Edit mostly your own folders (see `.github/CODEOWNERS`).

## Team

Leen Itani · Nanar Lilas · Alaa Kalach. Course: Agentic Systems, AUB, Fall 2026.
