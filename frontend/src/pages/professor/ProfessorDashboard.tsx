import { useCallback, useEffect, useState } from "react";
import { RequestsSection } from "./RequestsSection";
import { Button, Flash, Loading, Notice } from "../../components/ui";
import { TeamNameModal } from "./modals/TeamNameModal";
import { SyncStaleBanner } from "../../components/SyncStaleBanner";
import { listPods, listMyKeys, listAccessRequests, getBudgetSummary, getGroupBudget, listGroups } from "../../lib/api/endpoints";
import { useAuth } from "../../lib/auth";
import { usd } from "../../lib/money";
import { useAsync } from "../../lib/useAsync";
import { BudgetRibbon } from "./BudgetRibbon";
import { TeamCard } from "./TeamCard";
import { ResourcesSection } from "./ResourcesSection";
import { EscalationsSlot } from "./EscalationsSlot";
import { RecentActivity } from "./RecentActivity";
import { AccountsSection } from "./AccountsSection";
import { WeeklyReport } from "../reports/WeeklyReport";
import { AskAnalyst } from "../reports/AskAnalyst";

/** The professor's dashboard, in the order he uses it: how his money stands (the ribbon),
 *  what waits for his decision, his teams, his students' keys and pods, then last week. */
export function ProfessorDashboard() {
  const { me } = useAuth();
  const [creating, setCreating] = useState(false);
  const [teamNote, setTeamNote] = useState<string | null>(null);

  const { data, error, loading, reload } = useAsync(async () => {
    const [summary, groups, pending, keys, pods] = await Promise.all([
      getBudgetSummary(),
      listGroups(),
      listAccessRequests({ status: "pending" }),
      listMyKeys(),
      listPods(),
    ]);
    const mine = groups.filter((g) => g.professor_id === me?.professor_id);
    const ids = new Set(mine.map((g) => g.id));
    const budgets = await Promise.all(mine.map((g) => getGroupBudget(g.id)));
    return {
      summary,
      groups: mine,
      teams: mine.map((group, i) => ({ group, budget: budgets[i] })),
      requests: pending.filter((r) => ids.has(r.group_id)),
      keys: keys.filter((k) => ids.has(k.group_id)),
      pods: pods.filter((p) => ids.has(p.group_id)),
    };
  }, [me?.professor_id], { refreshEveryMs: 30_000 });

  // After any change on this page (a rename, a delete, a top-up...), the dashboard reloads and
  // so do the parts that load on their own (Recent activity, the budget assistant): `changes`
  // tells them something changed, so nothing waits for a page refresh.
  const [changes, setChanges] = useState(0);
  const changed = useCallback(async () => {
    await reload();
    setChanges((n) => n + 1);
  }, [reload]);

  useEffect(() => {
    const onChange = () => void reload();
    window.addEventListener("mock:changed", onChange);
    return () => window.removeEventListener("mock:changed", onChange);
  }, [reload]);

  if (error && !data) return <Notice kind="error">Couldn't load your dashboard: {error.message}</Notice>;
  if (!data) return <Loading what="your teams" />;

  return (
    <div className="prof">
      <div className="hero-band prof-hero">
        <section className="hero" aria-busy={loading}>
          <h1>{monthName(data.summary.period)}</h1>
          <p>{syncedText(data.summary.last_sync_run_at ?? data.summary.last_synced_at)}</p>
        </section>
        <SyncStaleBanner stale={data.summary.sync_stale} lastRun={data.summary.last_sync_run_at} />
        <BudgetRibbon summary={data.summary} teams={data.teams} />
      </div>

      <section className="prof-section" aria-labelledby="h-attention">
        <div className="prof-section-head">
          <div>
            <h2 id="h-attention">Needs your attention</h2>
            <p className="muted">Students waiting for access, and the budget assistant's suggestions</p>
          </div>
        </div>
        <div className="prof-attention">
          <RequestsSection requests={data.requests} onChange={changed} />
          <EscalationsSlot refreshKey={changes} onDecided={changed} />
        </div>
      </section>

      <section className="prof-section" aria-labelledby="h-teams">
        <div className="prof-section-head">
          <div>
            <h2 id="h-teams">Your teams</h2>
            <p className="muted">
              {data.teams.length === 1 ? "1 team" : `${data.teams.length} teams`} this month
            </p>
          </div>
          <Button onClick={() => (setTeamNote(null), setCreating(true))}>New team</Button>
        </div>
        <Flash text={teamNote} onClose={() => setTeamNote(null)} />
        {data.teams.length === 0 ? (
          <p className="panel-empty">You have no teams yet. Create one with New team to start giving budgets.</p>
        ) : (
          <div className="team-grid">
            {data.teams.map((t) => (
              <TeamCard key={t.group.id} group={t.group} budget={t.budget}
                unallocated={data.summary.unallocated} onChange={changed}
                onDeleted={(name, returned) => setTeamNote(
                  `${name} was deleted.${Number(returned) > 0 ? ` Its unspent ${usd(returned)} is yours to give again.` : ""}`,
                )} />
            ))}
          </div>
        )}
      </section>

      <TeamNameModal open={creating} onClose={() => setCreating(false)}
        onDone={async (team) => {
          setCreating(false);
          setTeamNote(`${team.name} was created. Give it a monthly budget (Edit budget, in its ⋯ menu), then add its students with Members.`);
          await changed();
        }} />

      <ResourcesSection teams={data.groups} keys={data.keys} pods={data.pods} onChange={changed} />

      {me?.professor_id && <AccountsSection professorId={me.professor_id} onChange={changed} />}

      <RecentActivity refreshKey={changes} />

      <details className="prof-fold">
        <summary>Last week's report</summary>
        <WeeklyReport email="weekly_professor" refreshKey={changes} />
      </details>

      <AskAnalyst role="professor" />
    </div>
  );
}

function monthName(period: string): string {
  return new Date(`${period}-01T12:00:00`).toLocaleDateString("en-US", { month: "long", year: "numeric" });
}

/** When the sync last ran: the time it finished, not the newest reading of this professor's own
 *  keys and pods (a team with nothing running has no new readings, but its usage is up to date). */
function syncedText(at: string | null): string {
  if (!at) return "Usage hasn't been synced yet.";
  const minutes = Math.max(0, Math.round((Date.now() - new Date(at).getTime()) / 60_000));
  if (minutes < 1) return "Usage synced just now.";
  if (minutes < 120) return `Usage last synced ${minutes} min ago.`;
  return `Usage last synced ${new Date(at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}.`;
}