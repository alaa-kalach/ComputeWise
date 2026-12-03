import { Fragment, useState } from "react";

import { Button, Notice, Tag } from "../../components/ui";
import { revokeKey, startPod, stopPod, terminatePod } from "../../lib/api/endpoints";
import type { Group, KeySummary, Pod } from "../../lib/api/types";
import { perHour, usd } from "../../lib/money";
import { ConfirmModal } from "./modals/ConfirmModal";
import { RowMenu, type MenuItem } from "./RowMenu";

type Row =
  | { kind: "key"; id: string; group_id: string; student: string; key: KeySummary }
  | { kind: "pod"; id: string; group_id: string; student: string; pod: Pod };

type Kind = "all" | "key" | "pod";

interface Confirm {
  title: string;
  text: string;
  label: string;
  action: () => Promise<unknown>;
}

/** Keys and pods: a table on wide screens, a list of small cards on a phone. Stop and Start are
 *  buttons; Revoke and Terminate can't be undone, so they sit in the row's "⋯" menu and ask
 *  for confirmation. */
export function ResourcesSection({
  teams,
  keys,
  pods,
  onChange,
}: {
  teams: Group[];
  keys: KeySummary[];
  pods: Pod[];
  onChange: () => Promise<void>;
}) {
  const [team, setTeam] = useState("all");
  const [kind, setKind] = useState<Kind>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ where: string; text: string } | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  // Revoked keys are history: hidden unless asked for, so a student who got a new key after a
  // revoke shows up once, not twice.
  const [showRevoked, setShowRevoked] = useState(false);

  const teamName = (id: string) => teams.find((t) => t.id === id)?.name ?? "";

  const rows: Row[] = [
    ...keys.map((k) => ({ kind: "key" as const, id: k.id, group_id: k.group_id, student: k.user_name, key: k })),
    ...pods.map((p) => ({ kind: "pod" as const, id: p.id, group_id: p.group_id, student: p.user_name, pod: p })),
  ].filter((r) => (team === "all" || r.group_id === team) && (kind === "all" || r.kind === kind));
  const revokedCount = rows.filter((r) => r.kind === "key" && r.key.status === "disabled").length;
  const shown = rows
    .filter((r) => showRevoked || !(r.kind === "key" && r.key.status === "disabled"))
    .sort((a, b) => teamName(a.group_id).localeCompare(teamName(b.group_id)) || a.student.localeCompare(b.student));

  // Stop and Start run right away; their errors show under the row.
  const run = async (id: string, action: () => Promise<unknown>) => {
    setBusy(id);
    setError(null);
    try {
      await action();
      await onChange();
    } catch (e) {
      setError({ where: id, text: e instanceof Error ? e.message : "Something went wrong" });
    } finally {
      setBusy(null);
    }
  };

  const dangerItems = (r: Row): MenuItem[] => {
    if (r.kind === "key" && r.key.status !== "disabled") {
      return [{ label: "Revoke key", danger: true, onSelect: () => setConfirm({
        title: `Revoke ${r.student}'s key?`,
        text: "The key stops working right away and can't be turned back on.",
        label: "Revoke",
        action: () => revokeKey(r.id),
      }) }];
    }
    if (r.kind === "pod" && r.pod.state === "stopped") {
      return [{ label: "Terminate pod", danger: true, onSelect: () => setConfirm({
        title: `Terminate ${r.student}'s pod?`,
        text: "This deletes the pod and everything saved on its disk. It can't be undone.",
        label: "Terminate",
        action: () => terminatePod(r.id),
      }) }];
    }
    return [];
  };

  return (
    <section className="prof-section" aria-labelledby="h-resources">
      <div className="prof-section-head">
        <div>
          <h2 id="h-resources">Keys and pods</h2>
          <p className="muted">What your students are using this month</p>
        </div>
        <div className="res-filters">
          <div className="chips" role="group" aria-label="Show">
            {([["all", "All"], ["key", "Keys"], ["pod", "Pods"]] as [Kind, string][]).map(([k, label]) => (
              <button key={k} type="button" className="chip" aria-pressed={kind === k} onClick={() => setKind(k)}>
                {label}
              </button>
            ))}
          </div>
          {teams.length > 1 && (
            <select className="select res-team" aria-label="Filter by team" value={team} onChange={(e) => setTeam(e.target.value)}>
              <option value="all">All teams</option>
              {teams.map((t) => (
                <option key={t.id} value={t.id}>{t.name}</option>
              ))}
            </select>
          )}
        </div>
      </div>

      {shown.length === 0 ? (
        <p className="panel-empty">{revokedCount > 0 ? "No active keys or pods." : "No keys or pods yet."}</p>
      ) : (
        <table className="res-table">
          <thead>
            <tr>
              <th scope="col">Student</th>
              <th scope="col">Team</th>
              <th scope="col">What</th>
              <th scope="col" className="num">This month</th>
              <th scope="col">Status</th>
              <th scope="col"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <Fragment key={`${r.kind}-${r.id}`}>
                <tr>
                  <th scope="row">{r.student}</th>
                  <td data-label="Team">{teamName(r.group_id)}</td>
                  <td data-label="What">{r.kind === "key" ? "OpenRouter key" : `GPU pod, ${r.pod.gpu_name}`}</td>
                  <td data-label="This month" className="num">
                    {r.kind === "key" ? keyMoney(r.key) : usd(r.pod.spent_this_month_usd)}
                  </td>
                  <td data-label="Status">
                    {r.kind === "key" ? <KeyStatus k={r.key} /> : <PodStatus p={r.pod} />}
                  </td>
                  <td className="res-actions">
                    {r.kind === "pod" && (r.pod.state === "running" || r.pod.state === "starting") && (
                      <Button size="sm" busy={busy === r.id} onClick={() => run(r.id, () => stopPod(r.id))}>Stop</Button>
                    )}
                    {r.kind === "pod" && r.pod.state === "stopped" && (
                      <Button size="sm" busy={busy === r.id} onClick={() => run(r.id, () => startPod(r.id))}>Start</Button>
                    )}
                    <RowMenu label={`More for ${r.student}'s ${r.kind === "key" ? "key" : "pod"}`} items={dangerItems(r)} />
                  </td>
                </tr>
                {error?.where === r.id && (
                  <tr className="res-error">
                    <td colSpan={6}><Notice kind="error">{error.text}</Notice></td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      )}

      {revokedCount > 0 && (
        <div className="res-more">
          <Button size="sm" variant="quiet" onClick={() => setShowRevoked((v) => !v)}>
            {showRevoked ? "Hide revoked keys" : `Show revoked keys (${revokedCount})`}
          </Button>
        </div>
      )}

      <ConfirmModal
        open={confirm !== null}
        title={confirm?.title ?? ""}
        confirmLabel={confirm?.label ?? ""}
        onCancel={() => setConfirm(null)}
        onConfirm={async () => {
          await confirm!.action();
          setConfirm(null);
          await onChange();
        }}
      >
        <p>{confirm?.text}</p>
      </ConfirmModal>
    </section>
  );
}

const STOPPED_BY: Record<string, string> = {
  owner: "by the student",
  professor: "by you",
  watchdog: "less than 5 min of budget left", // the watchdog stops pods before the budget runs out
};

function keyMoney(k: KeySummary): string {
  return k.limit_usd ? `${usd(k.usage_usd)} of ${usd(k.limit_usd)}` : usd(k.usage_usd);
}

function KeyStatus({ k }: { k: KeySummary }) {
  if (k.status === "disabled") return <span className="res-status"><Tag>Revoked</Tag></span>;
  if (k.status === "capped") {
    return <span className="res-status"><Tag tone="out">Capped</Tag><small>team budget used up</small></span>;
  }
  return <span className="res-status"><Tag tone="ok">Active</Tag></span>;
}

function PodStatus({ p }: { p: Pod }) {
  if (p.state === "running") {
    return <span className="res-status"><Tag tone="ok" busy>Running</Tag><small>{perHour(p.price_per_hour)}</small></span>;
  }
  if (p.state === "starting") return <span className="res-status"><Tag tone="low" busy>Starting</Tag></span>;
  if (p.state === "terminated") return <span className="res-status"><Tag>Terminated</Tag></span>;
  const by = p.stopped_by ? STOPPED_BY[p.stopped_by] : "";
  return (
    <span className="res-status">
      <Tag>Stopped</Tag>
      <small>{by ? `${by}, ` : ""}disk {perHour(p.storage_per_hour)}</small>
    </span>
  );
}