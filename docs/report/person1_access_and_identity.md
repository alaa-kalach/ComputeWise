# Access and identity

*Report chapters by Person 1: roles and authorization, provider credentials, access requests,
and the RunPod adapter. Each chapter states the requirement from the design, how it is built,
the decisions behind it, and how it is tested. Decision numbers (D1, D21, ...) refer to
`docs/decisions.md`.*

---

## 1. Roles and authorization

### 1.1 Requirement

ComputeWise has three roles: the **department admin**, who observes spend, bills
professors and owns department-level provider accounts; the **professor** (the design's
"Sub-admin"), who runs groups such as FYP teams and labs, assigns budgets and approves
access; and the **user** (student), who works inside the budget of the groups he belongs
to. A person may hold more than one role, and a student may belong to groups under
several professors, with a separate budget under each.

The design adds one rule that shapes everything else. Only a group's own professor
approves access, issues or revokes keys, sets budgets, suspends members and stops or
starts other people's pods (D21). The department admin observes. He manages a group only
if he also holds the professor role and owns that group.

### 1.2 Login and identity

Login uses Supabase Auth with email and password. Public sign-up is off (D10): a person
can only sign in if a row for him already exists in `users`, created by the seed, by a
department admin adding a professor, or by a professor adding a student. On the first
login the backend links the Supabase account to that row by email (`users.auth_id`),
audits the link as `user.link_login`, and from then on identifies the user by `auth_id`.
The frontend uses supabase-js only to obtain the access token. Supabase's Data API is
disabled, and all data goes through the FastAPI backend with `Authorization: Bearer <token>`.

`app/core/auth.py` verifies the token (issuer, audience, expiry, signature) and builds a
`CurrentUser`: the `User` row, the **set** of roles held, the departments administered,
and, for professors, the `professors.id` and department. Roles are not a column on the
user. They are rows in membership tables (`department_admins`, `professors`,
`group_members`), exactly as in the design's data model, so combining roles needs no
special case. `GET /me` returns a primary `role` (which dashboard to open first) and the
full `roles` list. The frontend shows a view switch when there is more than one.

### 1.3 One scoping layer

All authorization lives in one place, `app/core/scoping.py`. Every endpoint takes a
`scope: ScopeDep` and either queries through it (`scope.groups()`,
`scope.issued_resources()`, `scope.ledger_entries()`, ...) or asks it a question
(`scope.require_group(id)`, `scope.require_manage_group(id)`). No endpoint writes its own
permission logic (D11). The scope computes the caller's **subtree** once per request,
as the union of what each of his roles can see:

| Role | Sees | Manages |
|---|---|---|
| Department admin | every professor, group, budget and report in his department | professors, department credentials, professor ceilings |
| Professor | his own groups, their members, requests, keys, pods and budgets | the same groups (`require_manage_group`) |
| User | his groups, his own requests, keys and pods, and his teams' totals | nothing; he requests access and launches or stops his own pods |

Two status codes carry the rules:

* **404 outside your scope.** A professor asking for another professor's group gets the
  same answer as for an id that does not exist, so ids of other people's objects don't
  leak. A test checks that the two responses are identical.
* **403 inside your scope without the right role.** A student who tries to raise his own
  budget, or a department admin who tries to approve a request, sees the object but is
  refused the action.

`require_manage_group` passes only when the caller holds the professor role **and** owns
the group. This one check covers approving and rejecting access, issuing and revoking
keys, budget and member changes, suspensions, and stopping or starting someone else's pod.
The B3 key-issuing endpoint and the escalation executors call the same check, so the rule
cannot drift between features.

### 1.4 Combined roles and several professors

Combined roles fall out of the union. A department admin who is also a professor manages
his own groups and only observes the rest. A student in FYP Team 1 (Prof. A) and in the
Research Lab (Prof. B) gets two memberships. His budget, requests, key and pods are kept
per group, and the user dashboard shows one section per group. The ledger is keyed by
group, so the two budgets cannot mix. `test_two_professors.py` checks this through the API.

### 1.5 Audit

Every state-changing action calls `write_audit()` inside the same transaction as the
change, so the action and its record are saved together or not at all (D12). Action names
follow `thing.verb` (`access_request.approve`, `key.issue`, `pod.stop`, `budget.update`).
Values under keys that look like secrets (`api_key`, `secret`, `management_key`, ...)
are redacted before they reach the log. The `audit_log` table, like `ledger_entries`, is
append-only: a database trigger rejects `UPDATE` and `DELETE`. Actions the system takes
on its own (the sync job, the watchdog) are recorded with no actor.

### 1.6 Testing

* `test_authorization_matrix.py` (87 cases) calls every endpoint as every kind of caller
  who should be refused: a professor reaching into another professor's group, a student
  outside his group, a student inside his group trying a professor's action, and a
  department admin without the professor role trying to approve, issue, revoke, top up,
  suspend or stop. Each refused call must return 404 or 403 **and** leave the database
  unchanged: no ledger entry, no audit entry, no status change. A control test shows that
  the snapshot does detect a permitted change.
* `test_audit_trail.py` walks through every action the design lists (approval, rejection,
  key issue, key revoke, limit change, pod launch, stop, start and terminate, suspension,
  budget change, top-up, correction, professor and credential changes). It checks that
  each leaves exactly one audit entry with the right action, target and actor, that
  automatic actions (watchdog cap and stop) have no actor, and that refused actions leave
  none.
* `test_scoping.py`, `test_auth.py` and `test_two_professors.py` cover the scope helper,
  token verification and separate budgets under two professors.

---

## 2. Provider credentials

### 2.1 Requirement

Both the department and professors can own provider credentials: an OpenRouter
management key or a RunPod API key. The department can **grant** its credential to
specific professors, optionally with a USD ceiling. A professor uses one active
credential per provider (his own or a granted one) and can never read it. Every spend
entry records which credential paid, so department reports can split **billable** spend
(department credentials, charged back) from **observed** spend (professors' own
accounts, monitored only). Revoking a credential or a grant must cut off everything
issued under it.

### 2.2 Storage and secrecy

A secret is checked with the provider (a harmless read call) before it is saved, so a
typo is caught at entry and not at the first student's launch. It is then encrypted with
**Fernet** (AES-128-CBC with an HMAC) before it reaches the database (`app/core/crypto.py`).
The key, `FERNET_KEY`, is shared privately by the team and never committed (D13). No
response model has a field that could hold the secret, and the request model reads it as a
`SecretStr`. The audit helper redacts it as well. Tests assert that the secret appears in
no response body and no audit entry, and that the stored value decrypts back to the
original.

### 2.3 Ownership, grants and binding

`provider_credentials` has an `owner_type` (`department` or `professor`) and `owner_id`.
`credential_grants` lends a department credential to one professor with an optional
`ceiling_usd`. `professor_provider_binding` has the primary key `(professor_id, provider)`,
so the database itself guarantees **one active credential per provider per professor**.
A professor's first usable credential for a provider is bound automatically. Adding a
second one does not switch the binding: he switches explicitly with `PUT /bindings/{provider}`.

The rest of the backend never chooses a credential itself. It calls
`resolve_credential(session, professor_id, provider)`, which follows the binding and
checks that the credential is active and, for a department credential, that the grant is
still active. It returns the decrypted secret and the `credential_id`, or answers 409 when
the professor has nothing usable. The key-issuing and pod-launch endpoints store that
`credential_id` on the issued resource. The sync job copies it onto every spend entry,
which is what makes the billable/observed split possible.

The **grant ceiling** is deliberately separate from the professor's budget ceiling (A10).
The grant ceiling caps what one professor may spend **through one department account**.
The budget ceiling, set by the department as "ceiling" or "tracking only" (D1), caps what
he may allocate to his groups per month. It is stored as a professor-level budget policy
and changed through ledger entries, never by editing a field.

### 2.4 Revocation

Revoking a credential (`DELETE /credentials/{id}`) or one grant runs every function
registered with `@on_credential_revoked`, inside the same transaction. The enforcement
module registers the cascade there. It disables every OpenRouter key issued under the
credential and stops (never terminates, D3) every running pod, then records each as
`key.disable` or `pod.stop` with the reason. If the provider cannot be reached at that
moment, the revocation still commits, and the next sync's sweep finishes the cut-off.
Removing a professor revokes his department grants through the same hook.

### 2.5 Testing

`test_credentials.py` (39 tests) covers scoped listing without secrets, encryption at
rest, automatic first binding, one binding per provider, switching only to a credential
the professor owns or was granted, grants and ceilings by the department admin only, and
the revoke hook. The enforcement tests (Person 2) check the cascade end to end: a
revocation stops the pods and disables the keys at once, and a provider that is down at
revoke time is cut off by the next sync.

---

## 3. Groups and access requests

### 3.1 Requirement

The design's flow is the same for both providers: *the student requests access → the
professor approves → the system issues the key or enables pod launching → usage sync
starts.* Professors must also be able to suspend a member without removing his history,
and every decision must be audited.

### 3.2 Groups and members

A professor creates groups and adds members by email (`POST /groups/{id}/members`). An
unknown email creates the user and, when a Supabase service key is configured, sends a
sign-in invite. Members are `active` or `suspended`. Suspending a member stops his access
**in that group only**, since he may be in another professor's group. His OpenRouter keys
there are disabled and his pods there are stopped. Reactivating him re-enables the keys
that the suspension disabled. His pods stay stopped and he starts them himself, so
nothing starts billing without the student knowing. Removal is refused once the member
has spent anything in the group or still has a live key or pod there. He is suspended
instead, so the ledger history stays attached to a real member.

### 3.3 Requests

A request names a group, a provider and an optional justification. Its life cycle:

```
           POST /access-requests                approve (group's professor)
 (none) ─────────────────────────▶ pending ───────────────────────────────▶ approved
                                      │
                                      │ reject, with an optional reason
                                      ▼
                                  rejected ──▶ the student may ask again
```

* A student can request access only in a group where he is an **active** member, and
  can't hold two open requests (pending or approved) for the same provider in a group.
* Only the group's professor decides (`require_manage_group`). The department sees every
  request but gets 403 on approve and reject. Another professor gets 404.
* Approval is refused (409) if the student is no longer an active member, or if the
  professor has no usable credential for that provider. The student would otherwise be
  "approved" with nothing to use. A request can be decided only once.
* The rejection reason is shown to the student on his dashboard.

What approval means differs by provider. For **OpenRouter**, the student fetches his key
with `POST /keys`. It is created at OpenRouter with a limit equal to his available budget,
shown **once** in that response, and only its hash is stored. For **RunPod**, approval
enables the student to launch his own pods (chapter 4). Both endpoints call
`require_approved_access`, which also refuses suspended members.

A revoked key no longer blocks a new one. Revoking is how a professor lets a student who
lost his key get a new one. A capped key still counts as live, because it re-opens after a
top-up, so a student can never hold two live keys in one group. (This was fixed in Week 4.
Before the fix, a revoked key blocked the student for good.)

### 3.4 Dashboards

The user dashboard has one section per group, each with the team budget and the
student's own limit if he has one, the AI-models panel (request, get the key once, its
usage against its limit) and the GPU-pods panel. The department dashboard shows spend
over time, totals per professor split into billable and observed, the professors with
their ceiling or tracking-only setting, department accounts and grants, and the monthly
billing report as a table and a CSV download. It offers a "Sync now" button. It has no
approve or issue actions, and a test asserts that those buttons are absent.

### 3.5 Testing

`test_requests.py` (23) and `test_groups.py` (32) cover the full flow, one open request
at a time, decide-once, the 403/404 split, approval refused without a credential or for a
suspended member, suspension and reactivation, and invites. `test_keys.py` and
`test_key_list_and_revoke.py` cover key issuing, including getting a new key after a
revoke. The frontend tests drive the same flows through the real components on the mock
API.

---

## 4. The RunPod adapter

### 4.1 Requirement

A RunPod API key gives access to the whole account, so students can never receive one.
A student launches a pod **through ComputeWise**. The backend creates the pod on the
owning account, tags it with the student and group, refuses launches the budget cannot
cover, and returns SSH or Jupyter connection details. Stopped pods can be resumed. The
design requires RunPod's API **v2** only, because v1 retired on 15 November 2026 (D14).

### 4.2 Probing the real API first

Before writing the adapter we ran `scripts/runpod_probe.py` against the live API with a
$2 budget. It launched one RTX A2000 community pod for about a minute, then stopped,
restarted and terminated it, and read billing twice, seven hours apart. Every response is
saved, with secrets redacted, in `docs/notes/runpod_samples/`, and the findings are in
`docs/notes/runpod.md`. The mock adapter replays these shapes, so the rest of the team
built against real responses from Week 1. The probe changed the design in four places:

1. **`RUNNING` does not mean ready.** Create returns `status: RUNNING` at once. The pod
   is actually up when `runtime` becomes non-null, about 30 s later. ComputeWise reports
   the pod as `starting` until then and shows connection details only after that.
2. **Terminated pods disappear.** `terminate` returns 204, and the pod then answers 404
   for good. ComputeWise therefore keeps its own history in `issued_resources`, and a 404
   on a known pod is recorded as terminated.
3. **Billing lags.** Billing records for the pod were absent one minute after it ended
   and present seven hours later. Billing cannot drive live enforcement. Each sync
   instead **estimates** pod spend as hourly cost × running time plus storage, and later
   reconciles it with the billed amount as an adjustment entry (D15). The probe validated
   the estimate: it billed 34 s of GPU time against our measured ~33 s.
4. **Stopped pods still cost money.** A stopped pod keeps its volume, billed at about
   $0.20 per GB per month. The adapter reports this storage rate, and the watchdog counts
   it as spend, so disks cannot quietly overrun a budget (D3).

### 4.3 Design of the adapter

`app/adapters/runpod.py` implements the shared `ProviderAdapter` interface (issue,
revoke, stop, resume, fetch usage, set limit) over plain HTTP with `httpx` and `Decimal`
money. It has no database and no audit, which keeps it testable against recorded
responses. Three RunPod-only calls serve the pod endpoints. `list_gpus(cloud)` returns
the live catalog with price and availability per cloud. `pod_status(ref)` returns the
live state, connection details and GPU use. `hourly_rates(...)` returns GPU plus storage
cost for a configuration. RunPod errors are mapped to a small set of exceptions the rest
of the system understands: `ResourceNotFound`, `ProviderUnavailable`, `NoCapacity`
(no GPU free) and `InsufficientBalance` (the account behind the credential has no credit).
`set_limit` raises `NotSupported`, because RunPod has no per-pod budget cap. That gap is
exactly why the system runs its own watchdog.

### 4.4 The pod endpoints

`app/access/pods.py` exposes the GPU catalog (`GET /runpod/gpus`), launch, list, detail,
stop, start and terminate. A launch goes through these steps:

1. **Scope and access.** The group must be in the caller's scope (404 otherwise), and the
   caller must have **approved RunPod access** there and be an active member (403
   otherwise). This deliberately does not use the professor-only check: approved students
   launch their own pods (D21).
2. **Credential.** `resolve_credential` picks the professor's bound RunPod account.
3. **Pre-launch check.** The GPU must be offered on the chosen cloud with availability
   other than `none`. The caller's available budget in that group (the team's remaining
   balance, limited by his own user budget if he has one) must cover **at least one
   hour** of GPU plus storage. One hour is RunPod's own minimum credit to start a pod.
   Two hours would have blocked mid-range GPUs on the $2 test budgets (D16). A refusal
   comes back as a structured 409 with `reason`, `needed_usd` and `remaining_usd`, which
   the launch form shows as-is.
4. **Create and tag.** The pod is named `cw-<group8>-<user8>` (D17), with its exact
   configuration and rates stored in `issued_resources`, which is the source of truth for
   ownership. The launch is audited with the paying credential and whether it is billable.
   If saving fails after RunPod created the pod, the pod is terminated again, so nothing
   runs that ComputeWise does not track.

**Connection details.** `GET /pods/{id}` asks RunPod for the live state. The first time
it sees the pod's `runtime`, it records the pod as ready. From then on it returns the SSH
proxy command (works on any network), direct SSH when exposed, and the Jupyter URL. The
**Jupyter password** comes from the pod's environment. It is returned to the pod's owner
only and is never stored or logged. If RunPod cannot be reached, the stored state is shown.

**Stop, start and terminate.** The owner, or the group's professor, may stop, start or
terminate a pod. Other students cannot even see a teammate's pod (404), and the
department admin observes only (403). Stop keeps the volume. Start runs the same
pre-launch check as a launch, because a resumed pod bills again. Terminate deletes the
volume and needs an explicit confirmation in the dashboard. Each action is audited, and
the dashboard shows who stopped a pod: its owner, the professor, or the watchdog when the
budget ran out.

### 4.5 Testing

`tests/adapters/test_runpod.py` (25 tests) runs the adapter against the recorded v2
responses: parsing, readiness, connection details, error mapping, storage rates and usage
from billing. `tests/access/test_pods.py` (33) covers the endpoints on the mock adapter:
attribution to the right group, connection details only once ready, the password for the
owner only, the one-hour budget check, unavailable GPUs, a provider outage (503),
suspended students, resume with the same check, a pod that vanished on RunPod, and who
may stop, start and terminate. The team's end-to-end run on the real providers, with $2
budgets, covers the same path on a real pod: launch, spend, watchdog stop, then terminate.

---

## Running the tests

All backend tests run with one command from `backend/`, against a throwaway Postgres
database in `TEST_DATABASE_URL`:

```bash
pip install -e ".[dev]"
pytest -q
```

At the end of Week 4 the suite has **645 tests passing** in about 15 seconds, and 356 of
them are in the access and identity area. Two cases are marked as expected failures: an
escalation outside the caller's scope answers 403 instead of 404 (owned by the insight
module). CI (`.github/workflows/ci.yml`) runs the backend suite against a Postgres 16
service, plus the frontend typecheck and tests, on every push and pull request.
