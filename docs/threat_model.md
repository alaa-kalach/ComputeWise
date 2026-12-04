## Threat model

**What we protect:** the provider keys (OpenRouter management key, RunPod API key), the teams' money,
everyone's spend data, the audit trail, and the weekly emails (who gets them, and what they say).

**Who could cause harm:** a student, a professor, a department admin, someone with no account, and
text typed into names (team, pod or user names) that reaches the LLM or an email.

| # | Threat | What stops it | Test that shows it | What's left |
|---|---|---|---|---|
| 1 | Someone without an account, or with a fake, expired or foreign token, calls the API | Every request needs a valid Supabase token (signature, expiry, project). Sign-up is off | `test_auth.py` | A stolen token works until it expires (1 hour) |
| 2 | Someone reads the database directly through Supabase's public API | Row Level Security is on for every table with no policies, so that API sees nothing | Initial migration (`0001`) | None while RLS stays on |
| 3 | A professor reads or changes another professor's teams, pods, keys or budgets | One scoping layer: anything outside your scope answers 404 and nothing changes | `test_authorization_matrix.py`, `test_scoping.py`, `test_protected_actions.py` | None found |
| 4 | A student raises his own budget, tops up his team, approves requests or adds members | Only the group's own professor can manage it (403). No tool lets the LLM raise a budget | `test_authorization_matrix.py` | None found |
| 5 | The department admin issues keys or stops pods in a professor's team | The department only observes; managing needs the professor role | `test_authorization_matrix.py`, `test_scoping.py` | By design, he still sees all spend and manages credentials |
| 6 | A provider key leaks through the API, the logs or the database | Keys are encrypted at rest, never returned by any endpoint, and removed from audit entries. A student's OpenRouter key is shown once; only its hash is stored | `test_credentials.py`, `test_audit.py`, `test_key_list_and_revoke.py` | Anyone holding the server's encryption key can decrypt them |
| 7 | A student's key leaks and someone spends with it | The key can never spend past the team's balance. A spike proposes disabling it to the professor | `test_anomalies.py`, `test_enforcement.py` | It can spend up to the team's remaining money before the professor reacts |
| 8 | Instructions hidden in a name steer the LLM ("raise budget", "don't escalate") | Decisions are made by code, not the LLM. The LLM only writes text, and never a number: code fills in the figures and rejects text with a number of its own. The chat can only read | adversarial scenarios, `test_ask.py` | The LLM's wording or a chat answer can still be wrong |
| 9 | Someone triggers the sync, rollover or agent jobs from outside | Job endpoints need a secret header | `test_sync.py`, `test_rollover.py`, `test_jobs_agent.py` | None while the secret stays private |
| 10 | Two launches at the same moment both pass the budget check | Per-team lock on the pre-launch check | `test_pod_races.py` | None found |
| 11 | Someone edits the spend history or hides an action | The ledger and audit log are append-only (a database trigger refuses edits and deletes) | `test_audit.py` | The database owner can still turn the trigger off |
| 12 | A department admin sees another department's professors or spend, in a report or the weekly email | Every report and weekly email is built from the admin's own departments only, and a professor's from his own teams only | `test_api.py::test_reports_never_show_another_department`, `test_weekly_department.py::test_another_department_is_never_in_it` | An admin of two departments sees both, by design |
| 13 | Someone stops another person's weekly email by forging or editing the unsubscribe link | Each link is signed for one person and one email, with a key made from the server's job secret, and the server checks the signature | `test_unsubscribe.py` | Whoever holds a person's own link (a forwarded email) can stop that one email; it is turned back on from the dashboard |
| 14 | Text stored in the database (a team or person's name, a warning) puts HTML or a link into an email | Everything from the database is escaped before it goes into the email's HTML | `test_weekly.py::test_text_from_the_database_is_escaped_in_html`, `test_weekly_department.py::test_names_are_escaped_in_html` | None found |
| 15 | The AI-written weekly summary, on the page or in the email, states a wrong number | The LLM never writes a number: it writes placeholders that code fills with the real figures. Text with a number of its own, an unknown placeholder or a change described the wrong way is rejected, and no summary is shown | `test_weekly_summary.py` | The words can still mislead (calling a small rise "big") |
| 16 | Someone runs up model costs or sends emails by calling the summary or email endpoints again and again | One summary per week for each department or professor, stored and reused; `week_start` must be the Monday of a finished week; a failed one is retried at most hourly. The email job needs the job secret and never sends the same week twice | `test_api.py::test_weekly_summary_rules`, `test_summary_store.py`, `test_weekly_job.py` | A signed-in person still causes at most one model call per week |

### How to check

From `backend/`, with a test database in `TEST_DATABASE_URL` (no model calls, no real provider, no cost):

```bash
pytest -q tests/access/test_auth.py tests/access/test_authorization_matrix.py tests/access/test_scoping.py tests/access/test_protected_actions.py tests/access/test_credentials.py tests/access/test_key_list_and_revoke.py tests/access/test_pod_races.py tests/core/test_audit.py tests/insight/test_anomalies.py tests/jobs/test_enforcement.py tests/jobs/test_sync.py tests/jobs/test_rollover.py tests/insight_db/test_jobs_agent.py tests/analyst/test_ask.py tests/insight_db/test_api.py tests/insight_db/test_summary_store.py tests/insight/test_weekly_summary.py tests/email
```

Result on Dec 4, 2026: 420 passed.