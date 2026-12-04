// Task 12: how the review's proposals were received. A live quality signal: a kind of proposal
// that people mostly reject is noise to them; the rejection notes say why.

import { useState } from "react";

import { Loading, Notice } from "../../components/ui";
import { getProposalReport } from "../../lib/api/endpoints";
import { useAsync } from "../../lib/useAsync";

const RANGES = [
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
  { days: 0, label: "All time" },
] as const;

const pct = (x: number | null) => (x === null ? "–" : `${Math.round(x * 100)}%`);

function hours(h: number | null): string {
  if (h === null) return "–";
  if (h < 1) return "under 1 h";
  if (h < 48) return `${Math.round(h)} h`;
  return `${Math.round(h / 24)} days`;
}

export function ProposalReport({ refreshKey = 0 }: { refreshKey?: number } = {}) {
  const [days, setDays] = useState<number>(0);
  // Refreshes in the background like the other sections: a professor deciding in his own tab
  // shows up here when this tab gets focus again, or within 30 seconds. refreshKey: at once
  // after a decision on this page.
  const { data, error } = useAsync(() => getProposalReport(days || undefined), [days, refreshKey], { refreshEveryMs: 30_000 });

  return (
    <section className="group" aria-labelledby="h-proposals">
      <div className="group-head">
        <div className="group-title">
          <h2 id="h-proposals">How proposals were received</h2>
          <span className="muted">What professors and the department did with the review's proposals</span>
        </div>
        <div className="segmented" role="group" aria-label="Which proposals">
          {RANGES.map((r) => (
            <button key={r.days} type="button" aria-pressed={r.days === days} onClick={() => setDays(r.days)}>
              {r.label}
            </button>
          ))}
        </div>
      </div>

      {error && !data && <Notice kind="error">Couldn't load the proposals: {error.message}</Notice>}
      {!data && !error && <Loading what="the proposals" />}
      {data && data.total === 0 && <p className="panel-empty">No proposals were made in this period.</p>}
      {data && data.total > 0 && (
        <>
          <p className="item-meta">
            {data.decided === 0
              ? data.total === 1
                ? "The one proposal hasn't been decided yet."
                : `None of the ${data.total} proposals has been decided yet.`
              : `${data.decided} of ${data.total} decided, ${pct(data.approval_rate)} approved` +
                (data.waiting > 0 ? `, ${data.waiting} still waiting.` : ".")}
          </p>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Proposal</th>
                  <th scope="col" className="num">Approved</th>
                  <th scope="col" className="num">Rejected</th>
                  <th scope="col" className="num">Waiting</th>
                  <th scope="col" className="num">Approval rate</th>
                  <th scope="col" className="num">Time to decide</th>
                </tr>
              </thead>
              <tbody>
                {data.kinds.map((k) => (
                  <tr key={k.kind}>
                    <th scope="row">{k.label}</th>
                    <td className="num">
                      {k.approved + k.failed}
                      {k.failed > 0 && <span className="item-meta"> ({k.failed} failed to run)</span>}
                    </td>
                    <td className="num">{k.rejected}</td>
                    <td className="num">{k.pending}</td>
                    <td className="num">{pct(k.approval_rate)}</td>
                    <td className="num">{hours(k.median_hours_to_decide)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.recent_rejections.length > 0 && (
            <>
              <h3 className="proposal-notes-title">Why proposals were rejected</h3>
              <ul className="activity-list">
                {data.recent_rejections.map((r, i) => (
                  <li key={i} className="activity-item">
                    <span className="activity-text">{r.note || "No reason given"}</span>
                    <span className="item-meta">
                      {r.label} · {new Date(r.decided_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
    </section>
  );
}
