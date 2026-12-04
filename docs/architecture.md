# Architecture, interfaces and one user's route

ComputeWise sits between lab members and two compute providers (OpenRouter keys, RunPod pods). It
decides who may use what, counts the money, stops spending at the limit, and asks a person when a
judgment call is needed.

## The parts

```mermaid
flowchart LR
  subgraph People
    S[Student]
    P[Professor]
    D[Department admin]
  end
  subgraph Browser
    FE[React dashboards<br/>one layout per role]
  end
  subgraph Backend["Backend (FastAPI)"]
    API[REST API<br/>access, budget, insight,<br/>analyst]
    JOBS["Job endpoints<br/>/jobs/sync, /jobs/rollover, /jobs/agent,<br/>/jobs/weekly-email (secret header)"]
    MAIL[Weekly emails<br/>professor and department]
    WD[Watchdog<br/>plain code, hard limits]
    WF[Review workflow<br/>rules in code]
    TOOLS[Tools<br/>11 tools, one contract]
    AN[Chat analyst<br/>read-only agent]
    ESC[Escalations<br/>and notifications]
  end
  DB[(Supabase Postgres<br/>ledger, audit log, escalations)]
  CRON[pg_cron<br/>every 5 min, daily, weekly, monthly]
  LLM[OpenAI model<br/>writes text, answers chat]
  ADP[Provider adapters<br/>OpenRouter, RunPod, mock]
  SMTP[Email provider<br/>Brevo SMTP]
  OR[OpenRouter]
  RP[RunPod]

  S & P & D --> FE --> API
  CRON -->|pg_net, X-Job-Secret| JOBS
  JOBS --> WD
  JOBS --> WF
  WF --> TOOLS
  AN --> TOOLS
  WF -. words only .-> LLM
  AN -. chooses tools, words the answer .-> LLM
  API --> DB
  TOOLS --> DB
  WD --> DB
  WF --> ESC --> DB
  API --> ADP
  WD --> ADP
  ESC -->|approved action| ADP
  ADP --> OR
  ADP --> RP
  JOBS --> MAIL
  MAIL -. summary words only .-> LLM
  MAIL --> SMTP
  SMTP --> P & D
```

| Part | What it does | Where |
|---|---|---|
| Dashboards | One page per role: student, professor, department (and platform admin). Supabase login; `GET /me` says the role. | `frontend/src/` |
| REST API | Groups, access requests, keys, pods, budgets, top-ups, escalations, notifications, reports, chat. Every route checks the caller's role and scope. | `backend/app/access`, `budget`, `insight`, `analyst`; contract in `docs/contract/openapi.yaml` |
| Sync | Every 5 minutes: read usage from the providers, write it to the ledger as spend, then run the watchdog. | `backend/app/jobs/sync.py` |
| Watchdog | The hard limits, in plain code: warn at 80%, stop pods when under 5 minutes of money is left, cap keys at 100%, cut off revoked access. It never waits for a human or a model. | `backend/app/jobs/watchdog.py` |
| Review workflow | Daily per team, weekly per professor. Rules in code decide; the model only words the text (code fills in every number), and a template stands in if its text breaks a rule. It proposes, it never acts. `REVIEW_MODE=agent` runs the evaluated agent instead. | `backend/app/workflow/` |
| Escalations | A proposal waits for a person. Approving it runs the real action, after checking the permission again. | `backend/app/insight/` |
| Chat analyst | A professor or the department asks in plain words. A read-only agent with scope-checked tools; nothing is written. | `backend/app/analyst/` |
| Adapters | One interface for OpenRouter, RunPod and a mock, so the rest never talks to a provider directly. | `backend/app/adapters/` |
| Audit log | Every change, who made it, written by one function. | `backend/app/core/audit.py` |
| Weekly report and summary | Last week's spend per team and professor against the week before, a short summary written by the model (it never writes a number: code fills in the figures), and questions to ask the chat analyst. The summary is made once per week and stored, so the page and the email share it. | `backend/app/insight/reports.py`, `weekly_summary.py`, `summary_store.py` |
| Weekly emails | Mondays, one per professor and one per department admin: the week's spend, warnings, proposals waiting, the summary and the questions as links. Never sent twice; each person can turn it off from his dashboard or a signed link in the email; every send is logged. | `backend/app/email/` |

## The interfaces between the parts

| Between | Interface | Rule |
|---|---|---|
| Browser and backend | REST, `docs/contract/openapi.yaml` (frozen; changes by pull request) | Money is a string, ids are UUIDs; the server decides what the caller may see |
| Scheduler and backend | `POST /jobs/*` with the `X-Job-Secret` header | Only pg_cron holds the secret; each call does one unit of work |
| Backend and providers | The adapter interface (create key, set limit, disable, fetch usage, fetch balance; launch, stop, start, terminate pod) | A provider that is down is skipped and retried; a lost reply is checked by name before anything is created twice |
| Workflow or agent and the system | The tool contract, `docs/tool_contracts.md` | Every answer has a status; a failure explains itself and changes nothing; the agent can only propose |
| Backend and the model | One `chat(messages, tools)` call | The model never gets a database handle; in the text it writes, the numbers are placeholders that code fills in |
| Backend and email | SMTP through one email provider (Brevo), also used by Supabase for invites and password resets | A failed send is retried for a passing fault, then logged; nothing is sent without a sender set up |

## The user's route through one task

**Task: a student runs a GPU pod, and the team's money runs short.**

1. **Ask.** The student signs in (Supabase), opens his team and asks for RunPod access. A request is
   created and audited.
2. **Approve.** Only that team's professor can approve (the department can see but not decide).
3. **Launch.** The student picks a GPU. The backend checks his approved access and that his budget
   covers at least an hour, with an hour set aside for each of the team's running pods. It refuses
   if the sync is stale. A per-team lock stops two launches passing the check at once. Then the
   adapter creates the pod on RunPod, named after the team and student.
4. **Count.** Every 5 minutes the sync reads RunPod's usage, writes spend lines to the ledger and
   saves a snapshot.
5. **Protect.** Right after, the watchdog runs. At 80% the team gets a warning. When under 5 minutes
   of money is left, the pod is stopped (the disk is kept). At 100%, keys are capped. This needs no
   person and no model.
6. **Review.** Each morning the workflow reads the team's budget, forecast, usage, idle pods and
   anomalies through the tools. If any read fails, or the data is more than 15 minutes old, it
   decides nothing. Otherwise the rules decide: warn the team, propose stopping an idle pod,
   propose disabling a spiking key, or propose moving budget from a sibling team. The model words
   each message; a template is used if it fails.
7. **Decide.** The proposal shows on the professor's dashboard with its evidence. He approves or
   rejects it in one click. On approval the system checks again that he owns the team and that the
   pod is still running, then stops it or moves the money, and writes the audit entry. A failure
   is shown on the card, and nothing is left half done.
8. **Escalate.** If a professor is heading past his grant ceiling, the weekly review escalates to
   the department admin, who sees it on the department page.
9. **Ask the analyst.** At any time the professor can ask the chat "why did FYP Team 2 spend so
   much?". The analyst calls read-only tools limited to his own teams and answers; it can explain
   how to stop a pod but cannot do it. Its per-team tools are enough for a professor's few teams; on
   a department of 106 teams the scale test showed it ran out of steps (74.3% right). We then added
   summary tools (`teams_at_risk`, `spend_by_team`, `spend_jumps`, `professor_budgets`, in
   `backend/app/analyst/summary_tools.py`) that return one short list for all the teams the asker may
   see, using the same rules and the same permission check; the same questions then scored 100%. That
   result is not blind: we changed the chat after seeing the questions (`evaluation/chat/README.md`).

```mermaid
sequenceDiagram
  actor St as Student
  actor Pr as Professor
  participant API as Backend
  participant RP as RunPod
  participant DB as Database
  participant Cron as pg_cron
  St->>API: request RunPod access
  Pr->>API: approve
  St->>API: launch pod
  API->>API: access, budget and sync checks, team lock
  API->>RP: create pod
  API->>DB: record pod and audit
  loop every 5 minutes
    Cron->>API: POST /jobs/sync
    API->>RP: fetch usage
    API->>DB: spend lines, snapshot
    API->>API: watchdog: warn 80%, stop pods, cap keys
  end
  Cron->>API: POST /jobs/agent (daily)
  API->>DB: read through the tools
  API->>DB: warning or pending proposal
  Pr->>API: approve the proposal
  API->>API: re-check permission
  API->>RP: stop pod
  API->>DB: audit
```

## What fails, and what the user sees

See `docs/failure_matrix.md`: each row has a test. In short, a provider outage refuses the action and
records nothing, a stale sync blocks launches and silences the review, a model outage means template
text, and a failed approval is shown on its card.
