import type { Group, GroupBudget, ProfessorBudgetSummary } from "../../lib/api/types";
import { usd } from "../../lib/money";

type Team = { group: Group; budget: GroupBudget };

const pos = (m: string | null | undefined) => Math.max(0, Number(m ?? 0));
const money = (n: number) => usd(n.toFixed(4));

/** "2026-12" -> "November": the month the rollover came from. */
function previousMonth(period: string): string {
  const [y, m] = period.split("-").map(Number);
  return new Date(Date.UTC(y, m - 2, 1)).toLocaleString("en-US", { month: "long", timeZone: "UTC" });
}

/** All of the professor's money in one bar: one stretch per team (what it spent, solid, and
 *  what it has left, faded), then the part not given to any team yet (hatched). The numbers
 *  underneath are its legend. */
export function BudgetRibbon({ summary, teams }: { summary: ProfessorBudgetSummary; teams: Team[] }) {
  const tracking = summary.ceiling === null;
  // What his budget is made of, when it's more than just this month's amount:
  // "$400.00 a month + $300.00 unused from November" (+ anything else the department changed).
  const ownRolled = pos(summary.rolled_over);
  const extra = tracking || summary.monthly_amount === null
    ? 0 : Number(summary.ceiling) - Number(summary.monthly_amount) - ownRolled;
  const fromDepartment = tracking || summary.monthly_amount === null || (ownRolled === 0 && Math.abs(extra) < 0.005)
    ? null
    : [
        `${usd(summary.monthly_amount)} a month`,
        ownRolled > 0 ? `+ ${money(ownRolled)} unused from ${previousMonth(summary.period)}` : null,
        Math.abs(extra) >= 0.005 ? `${extra > 0 ? "+" : "−"} ${money(Math.abs(extra))} changed by the department` : null,
      ].filter(Boolean).join(" ");
  const parts = teams.map(({ group, budget }) => ({
    id: group.id,
    name: group.name,
    spent: pos(budget.team.spent),
    left: pos(budget.team.remaining),
  }));
  const unallocated = tracking ? 0 : pos(summary.unallocated);
  const spent = parts.reduce((s, p) => s + p.spent, 0);
  const left = parts.reduce((s, p) => s + p.left, 0);
  // Unused money the teams carried over from last month (D2). It is in their "spent" and "left",
  // but not part of this month's budget from the department, so without it the numbers
  // wouldn't add up: spent + left + not given = budget + rolled over.
  const rolledOver = teams.reduce((s, t) => s + pos(t.budget.rolled_over), 0);
  const total = spent + left + unallocated || 1;
  const pct = (x: number) => `${(x / total) * 100}%`;

  const described = [
    ...parts.map((p) => `${p.name}: ${money(p.spent)} spent, ${money(p.left)} left`),
    tracking ? "tracking only, no ceiling" : `${money(unallocated)} not given to a team yet`,
  ].join("; ");

  return (
    <div className="ribbon-wrap">
      <div className="ribbon" role="img" aria-label={`Your money this month. ${described}.`}>
        {parts.map((p) => (
          <div key={p.id} className="ribbon-team" style={{ width: pct(p.spent + p.left) }} title={`${p.name}: ${money(p.spent)} spent, ${money(p.left)} left`}>
            <span className="ribbon-spent" style={{ width: p.spent + p.left > 0 ? `${(p.spent / (p.spent + p.left)) * 100}%` : 0 }} />
          </div>
        ))}
        {unallocated > 0 && <div className="ribbon-free" style={{ width: pct(unallocated) }} title={`${money(unallocated)} not given to a team yet`} />}
      </div>
      <div className="ribbon-names" aria-hidden="true">
        {parts.map((p) => (
          <span key={p.id} style={{ width: pct(p.spent + p.left) }}>{p.name}</span>
        ))}
        {unallocated > 0 && <span style={{ width: pct(unallocated) }}>Not given yet</span>}
      </div>

      <dl className="ribbon-legend">
        <div>
          <dt><i className="swatch swatch-spent" aria-hidden="true" />Spent by your teams</dt>
          <dd>{money(spent)}</dd>
        </div>
        <div>
          <dt><i className="swatch swatch-left" aria-hidden="true" />Left in your teams</dt>
          <dd>{money(left)}</dd>
        </div>
        {tracking ? (
          <div>
            <dt>Budget from the department</dt>
            <dd>Tracking only</dd>
          </div>
        ) : (
          <>
            <div>
              <dt><i className="swatch swatch-free" aria-hidden="true" />Not given to a team yet</dt>
              <dd>{usd(summary.unallocated)}</dd>
            </div>
            <div className="ribbon-ceiling">
              <dt>Your budget from the department</dt>
              <dd>{usd(summary.ceiling)}</dd>
              {fromDepartment && <p className="ribbon-note">{fromDepartment}</p>}
              {rolledOver > 0 && (
                <p className="ribbon-note">
                  + {money(rolledOver)} rolled over from {previousMonth(summary.period)}, already in your teams
                </p>
              )}
            </div>
          </>
        )}
      </dl>
    </div>
  );
}