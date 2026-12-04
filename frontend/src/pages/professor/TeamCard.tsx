import { useEffect, useState } from "react";
import { MembersModal } from "./modals/MembersModal";
import { BudgetMeter, BudgetTag, Button, Monogram, Notice, Tag } from "../../components/ui";
import type { Group, GroupBudget, Money } from "../../lib/api/types";
import { budgetLevel, usd } from "../../lib/money";
import { EditBudgetModal } from "./modals/EditBudgetModal";
import { TopUpModal } from "./modals/TopUpModal";
import { CorrectionModal } from "./modals/CorrectionModal";
import { TeamNameModal } from "./modals/TeamNameModal";
import { RowMenu } from "./RowMenu";

/** One team: what it has left (the big number), the meter, models vs GPU pods, and the
 *  actions. Top up and Members are buttons; the rarer ones are in the "⋯" menu. */
export function TeamCard({
  group: loaded,
  budget,
  unallocated,
  onChange,
}: {
  group: Group;
  budget: GroupBudget;
  unallocated: Money | null;
  onChange: () => Promise<void>;
}) {
  const [open, setOpen] = useState<"topup" | "edit" | "members" | "correct" | "rename" | null>(null);
  // The new name shows as soon as the rename succeeds, without waiting for the dashboard's reload.
  const [renamed, setRenamed] = useState<Group | null>(null);
  useEffect(() => {
    if (renamed && renamed.name === loaded.name) setRenamed(null); // the reload caught up
  }, [renamed, loaded.name]);
  const group = renamed && renamed.id === loaded.id ? { ...loaded, name: renamed.name } : loaded;
  const done = async () => {
    setOpen(null);
    await onChange();
  };
  const { team, by_provider, funding } = budget;
  // A team that was never given money (a new one) isn't "used up": it is waiting for a budget.
  const unfunded = Number(team.funded) === 0 && Number(team.spent) === 0;
  const level = unfunded ? "new" : budgetLevel(team.remaining, team.funded);
  const out = level === "out";

  return (
    <article className="team" data-level={level} aria-labelledby={`h-${group.id}`}>
      <header className="team-head">
        <Monogram name={group.name} />
        <div className="team-title">
          <h3 id={`h-${group.id}`}>{group.name}</h3>
          <span className="muted">{policyText(budget)}</span>
        </div>
        {unfunded ? <Tag>No budget yet</Tag> : <BudgetTag remaining={team.remaining} funded={team.funded} />}
      </header>

      <p className="team-left">
        <span className="team-left-amount">{usd(team.remaining)}</span>
        <span className="muted"> left of {usd(team.funded)}</span>
      </p>

      <BudgetMeter {...team} />

      <dl className="team-split">
        <div>
          <dt>Models</dt>
          <dd>{usd(by_provider.openrouter)}</dd>
        </div>
        <div>
          <dt>GPU pods</dt>
          <dd>{usd(by_provider.runpod)}</dd>
        </div>
      </dl>
      {funding && (
        <p className="team-funding">
          Paid by {funding.label}
          {funding.billable !== null && <> ({funding.billable ? "billable" : "observed"})</>}
        </p>
      )}

      {unfunded && (
        <Notice kind="info">
          This team has no money yet, so its students can't get keys or pods. Set its monthly budget to start.
        </Notice>
      )}
      {out && (
        <Notice kind="critical">
          Budget used up: keys are capped and pods are stopped. Top up to reopen the team.
        </Notice>
      )}

      <footer className="team-actions">
        {unfunded ? (
          <Button variant="primary" onClick={() => setOpen("edit")}>Set budget</Button>
        ) : (
          <Button variant={out ? "primary" : "secondary"} onClick={() => setOpen("topup")}>Top up</Button>
        )}
        <Button onClick={() => setOpen("members")}>Members</Button>
        <RowMenu label={`More for ${group.name}`} items={[
          { label: "Edit budget", onSelect: () => setOpen("edit") },
          { label: "Adjust balance", onSelect: () => setOpen("correct") },
          { label: "Rename", onSelect: () => setOpen("rename") },
        ]} />
      </footer>

      <TopUpModal open={open === "topup"} group={group} unallocated={unallocated}
        onClose={() => setOpen(null)} onDone={done} />
      <EditBudgetModal open={open === "edit"} group={group} policy={budget.policy} unallocated={unallocated}
        onClose={() => setOpen(null)} onDone={done} />
      <MembersModal open={open === "members"} group={group} teamRemaining={team.remaining}
        onClose={() => setOpen(null)} onChange={onChange} />
      <CorrectionModal open={open === "correct"} group={group} unallocated={unallocated}
        onClose={() => setOpen(null)} onDone={done} />
      <TeamNameModal open={open === "rename"} group={group} onClose={() => setOpen(null)}
        onDone={async (team) => {
          setRenamed(team);
          await done();
        }} />
    </article>
  );
}

function policyText(b: GroupBudget): string {
  if (!b.policy) return "No monthly budget set yet";
  let text = `${usd(b.policy.monthly_amount)} a month`;
  if (Number(b.rolled_over) > 0) text += `, plus ${usd(b.rolled_over)} rolled over`;
  else if (!b.policy.rollover) text += ", no rollover";
  return text;
}