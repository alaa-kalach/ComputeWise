# ComputeWise frontend

Vite + React + TypeScript. Supabase is used for login only; every piece of data comes from
our backend (D10).

## Run it

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173
npm test             # vitest: the mocks' rules and the screens
npm run build        # type-check + production build
```

## Mocks or the real API

One setting, in the repo-root `.env`:

| `VITE_USE_MOCKS` | What happens |
|---|---|
| unset or `true` | The browser answers every API call from `src/mocks/`. Sign in by picking a seed person; no backend, no Supabase. A "Mock tools" panel plays the parts that run on the server (the sync job recording spend, a professor approving), so a screen can be tried end to end in the browser. |
| `false` | Real login with Supabase (`VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`) and the real API at `VITE_API_URL` (default `http://localhost:8000`). |

The mock world is a copy of `backend/scripts/seed.py`: the same people, groups, budgets, keys
and pods, so a screen shows the numbers the real API will.

## Where things go

| Path | What |
|---|---|
| `src/lib/api/types.ts` | Types from `docs/contract/openapi.yaml`. Money is a string (`"12.5000"`), never a number. |
| `src/lib/api/endpoints.ts` | One typed function per API call. Pages use these, never `fetch`. |
| `src/lib/auth.tsx` | Login, `GET /me`, and the view switch for people with several roles (D21). |
| `src/lib/money.ts` | `usd()`, `perHour()`: formatting only. |
| `src/mocks/` | The mock server (`handlers.ts`) and its data (`world.ts`). Add a route here when you add an endpoint. |
| `src/components/ui/` | Shared pieces: `Button`, `Modal`, `Notice`, `Tag`, `CopyField`, `BudgetMeter`. |
| `src/app/` | Sign-in, the set-password screen (invites and resets), the unsubscribe page, the layout. |
| `src/pages/user/` | The student dashboard: keys, pods, budgets, access requests. |
| `src/pages/professor/` | The professor dashboard: teams, members, keys and pods, the budget assistant's proposals, recent activity. |
| `src/pages/department/` | The department dashboard: professors, accounts, billing, spend over time. |
| `src/pages/platform/` | The platform admin's page: enrolling departments. |
| `src/pages/reports/` | Shared by the professor and department dashboards: last week's report with its summary and questions, how proposals were received, and the chat analyst. |
| `src/styles.css` | Design tokens (colours, type, spacing) and all styles, light and dark. |
