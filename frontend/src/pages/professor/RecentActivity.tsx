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

/** What happened to the professor's teams lately, newest first (audit log, plain words). */
export function RecentActivity() {
  const { data, error } = useAsync(() => listActivity(15), [], { refreshEveryMs: 60_000 });

  // Folded like "Last week's report", so it doesn't take the whole page; opened on demand.
  return (
    <details className="prof-fold activity-fold">
      <summary>Recent activity</summary>
      <div className="activity-fold-body">
        <p className="muted">The latest changes to your teams, keys and pods</p>
        {error && !data && <Notice kind="error">Couldn't load recent activity: {error.message}</Notice>}
        {!data && !error && <Loading what="recent activity" />}
        {data && data.length === 0 && <p className="panel-empty">Nothing has happened in the last 30 days.</p>}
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
      </div>
    </details>
  );
}