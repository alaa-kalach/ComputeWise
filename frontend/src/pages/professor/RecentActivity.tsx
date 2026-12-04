import { useState } from "react";

import { Loading, Notice } from "../../components/ui";
import { listActivity } from "../../lib/api/endpoints";
import { useAsync } from "../../lib/useAsync";

/** "just now", "5 min ago", "3 h ago", "2 days ago". */
export function ago(iso: string, now = new Date()): string {
  const minutes = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.round(hours / 24)} days ago`;
}

/** The ranges the professor can pick, as the API accepts them (days). */
const RANGES = [
  { days: 1, label: "24 hours", empty: "the last 24 hours" },
  { days: 7, label: "7 days", empty: "the last 7 days" },
  { days: 30, label: "30 days", empty: "the last 30 days" },
] as const;
const MOST = 50; // the API's limit; past it, the page says only the newest are shown

/** What happened to the professor's teams lately, newest first (audit log, plain words). */
export function RecentActivity({ refreshKey = 0 }: { refreshKey?: number }) {
  const [days, setDays] = useState<number>(7);
  // refreshKey changes after anything the professor does on the dashboard, so it shows at once.
  const { data, error } = useAsync(() => listActivity(MOST, days), [days, refreshKey], { refreshEveryMs: 60_000 });
  const range = RANGES.find((r) => r.days === days) ?? RANGES[1];

  // Folded like "Last week's report", so it doesn't take the whole page; opened on demand.
  return (
    <details className="prof-fold activity-fold">
      <summary>Recent activity</summary>
      <div className="activity-fold-body">
        <div className="activity-head">
          <p className="muted">The latest changes to your teams, keys and pods</p>
          <div className="segmented" role="group" aria-label="How far back">
            {RANGES.map((r) => (
              <button key={r.days} type="button" aria-pressed={r.days === days} onClick={() => setDays(r.days)}>
                {r.label}
              </button>
            ))}
          </div>
        </div>
        {error && !data && <Notice kind="error">Couldn't load recent activity: {error.message}</Notice>}
        {!data && !error && <Loading what="recent activity" />}
        {data && data.length === 0 && <p className="panel-empty">Nothing has happened in {range.empty}.</p>}
        {data && data.length > 0 && (
          <ul className="activity-list">
            {data.map((a) => (
              <li key={a.id} className="activity-item">
                <span className="activity-text">{a.text}</span>
                <span className="item-meta">
                  {a.team_name ? `${a.team_name} · ` : ""}{a.by} · {ago(a.at)}
                </span>
              </li>
            ))}
          </ul>
        )}
        {data && data.length >= MOST && <p className="item-meta">Showing the {MOST} most recent.</p>}
      </div>
    </details>
  );
}