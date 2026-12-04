import { useState } from "react";

import { Loading, Notice, Tag } from "../../components/ui";
import { getEmailSettings, getWeeklyReport, getWeeklySummary, listGroups, setEmailSetting } from "../../lib/api/endpoints";
import type { WeeklyEmailKind } from "../../lib/api/types";
import { askTheAnalyst } from "./AskAnalyst";
import { usd } from "../../lib/money";
import { useAsync } from "../../lib/useAsync";

/** "+12.5%", "-8%", or a plain sentence when last week had no spend to compare with. */
function change(pct: number | null): string {
  if (pct === null) return "no spend the week before";
  const rounded = Math.round(pct * 10) / 10;
  return `${rounded > 0 ? "+" : ""}${rounded}% vs the week before`;
}

function weekRange(start: string): string {
  const from = new Date(`${start}T12:00:00`);
  const to = new Date(from);
  to.setDate(to.getDate() + 6);
  const fmt = (d: Date) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return `${fmt(from)} to ${fmt(to)}`;
}

const STATUS_ORDER = ["pending", "approved", "rejected", "failed"] as const;
const STATUS_TEXT: Record<(typeof STATUS_ORDER)[number], string> = {
  pending: "waiting",
  approved: "approved",
  rejected: "rejected",
  failed: "failed",
};

/** The budget assistant's proposals made during the report's week, and what became of them.
 *  The week's, not what is waiting now: that is on the dashboard's "Budget assistant" card. */
function proposalsMade(escalations: Record<string, number>): string {
  const counts = STATUS_ORDER.filter((s) => (escalations[s] ?? 0) > 0);
  const total = counts.reduce((n, s) => n + escalations[s], 0);
  if (total === 0) return "No proposals were made that week.";
  const parts = counts.map((s) => `${escalations[s]} ${STATUS_TEXT[s]}`).join(", ");
  return `${total} proposal${total === 1 ? " was" : "s were"} made that week (${parts}).`;
}

/** Task 7: the LLM's few sentences on top of the report. Loaded on its own, so the report never
 *  waits for the model; nothing is shown while it loads, when there is none, or if it fails. */
function Summary() {
  const { data } = useAsync(() => getWeeklySummary(), []);
  const questions = data?.questions ?? [];
  if (!data?.text && questions.length === 0) return null;
  return (
    <div className="weekly-summary" aria-label="Summary of last week">
      {data?.text && (
        <>
          <p>{data.text}</p>
          <p className="item-meta">Written by AI. Its numbers come from the figures below, filled in by code, never by the AI.</p>
        </>
      )}
      {questions.length > 0 && (
        // The summary says what happened; the analyst (the agent) can find out why.
        <div className="weekly-questions" role="group" aria-label="Ask the analyst why">
          <span className="item-meta">Ask the analyst:</span>
          {questions.map((q) => (
            <button key={q} type="button" className="analyst-example" onClick={() => askTheAnalyst(q)}>
              {q}
            </button>
          ))}
          <button type="button" className="weekly-ask-other" onClick={() => askTheAnalyst()}>
            Ask something else →
          </button>
        </div>
      )}
    </div>
  );
}

/** Task 10: "Email me this report every Monday", on or off. Each person decides for himself;
 *  shown only to someone who gets this email (a professor, or a department admin). */
function EmailSwitch({ kind }: { kind: WeeklyEmailKind }) {
  const { data } = useAsync(() => getEmailSettings(), []);
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const value = on ?? data?.[kind];
  if (value === null || value === undefined) return null;

  const change = async (next: boolean) => {
    setBusy(true);
    setError(null);
    try {
      setOn((await setEmailSetting(kind, next))[kind] ?? next);
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="weekly-email">
      <label className="check">
        <input type="checkbox" checked={value} disabled={busy} onChange={(e) => void change(e.target.checked)} />
        Email me this report every Monday
      </label>
      {error && <Notice kind="error">{error}</Notice>}
    </div>
  );
}

/** C7: the weekly report, this week against the week before. A professor sees his own row, the department sees all.
 *  `email` adds the switch for the weekly email of this view (task 10). */
export function WeeklyReport({ email, refreshKey = 0 }: { email?: WeeklyEmailKind; refreshKey?: number } = {}) {
  // refreshKey: reload after a change on the page (a renamed team shows its new name).
  const { data, error } = useAsync(async () => {
    const [report, groups] = await Promise.all([getWeeklyReport(), listGroups()]);
    return { report, names: new Map(groups.map((g) => [g.id, g.name])) };
  }, [refreshKey]);

  if (error && !data) return <Notice kind="error">Couldn't load the weekly report: {error.message}</Notice>;
  if (!data) return <Loading what="the weekly report" />;

  const { report, names } = data;

  return (
    <section className="group" aria-labelledby="h-weekly">
      <div className="group-head">
        <div className="group-title">
          <h2 id="h-weekly">Last week</h2>
          <span className="muted">{weekRange(report.week_start)}</span>
        </div>
        <Tag>{usd(report.totals.this_week_usd)} spent</Tag>
      </div>
      <p className="item-meta">{change(report.totals.change_pct)}</p>
      <p className="item-meta">{proposalsMade(report.escalations)}</p>

      <Summary />

      {report.rows.length === 0 && <p className="panel-empty">No spend recorded for this week.</p>}

      {report.rows.map((p) => (
        <div key={p.professor_id} className="item">
          <div className="row">
            <div className="grow">
              <div className="item-title">{p.professor_name}</div>
              <div className="item-meta">
                {usd(p.this_week_usd)} · {change(p.change_pct)}
              </div>
            </div>
            <div className="item-meta">
              Billed {usd(p.billable_usd)} · Watched {usd(p.observed_usd)}
            </div>
          </div>
          {p.groups.map((g, i) => (
            <div key={g.group_id ?? i} className="row">
              <div className="grow item-meta">{(g.group_id && names.get(g.group_id)) || "Unassigned"}</div>
              <div className="item-meta">
                {usd(g.this_week_usd)} · {change(g.change_pct)}
              </div>
            </div>
          ))}
        </div>
      ))}

      {email && <EmailSwitch kind={email} />}
    </section>
  );
}
