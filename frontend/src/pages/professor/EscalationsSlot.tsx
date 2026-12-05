import { useState } from "react";

import { Button, Modal, Notice, Tag } from "../../components/ui";
import { approveEscalation, listEscalations, rejectEscalation } from "../../lib/api/endpoints";
import type { Escalation, EscalationKind } from "../../lib/api/types";
import { useAsync } from "../../lib/useAsync";

const TITLE: Record<EscalationKind, string> = {
  propose_pod_stop: "Stop a pod",
  propose_key_disable: "Disable a key",
  propose_budget_change: "Move budget between teams",
  propose_pod_terminate: "Delete a long-stopped pod",
  escalate_to_department: "Needs the department",
};

const STATUS_TEXT: Record<Escalation["status"], string> = {
  pending: "Waiting for you",
  approved: "Approved",
  rejected: "Rejected",
  failed: "Approved, but it failed",
};

/** The reason is four lines: "ISSUE: ...", "EVIDENCE: ...", "PROPOSED ACTION: ...", "IF IGNORED: ...". */
function parseReason(reason: string): { label: string; text: string }[] {
  return reason
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const m = /^(ISSUE|EVIDENCE|PROPOSED ACTION|IF IGNORED)\s*:\s*(.*)$/i.exec(line);
      return m ? { label: sentence(m[1]), text: m[2] } : { label: "", text: line };
    });
}

/** "Needs the department" is a heads-up, not a proposal: there is nothing to approve or reject,
 *  only to acknowledge. The hourly check closes it by itself once the problem is gone. */
const NOTICE_KIND: EscalationKind = "escalate_to_department";

export function decidedText(e: Pick<Escalation, "kind" | "status" | "result">): string {
  if (e.kind === NOTICE_KIND && e.status === "approved") {
    return e.result?.resolved === true ? "Resolved" : "Acknowledged";
  }
  return STATUS_TEXT[e.status];
}

/** How many decided items "Recent decisions" shows. */
export const HISTORY_SIZES = [5, 10, 25] as const;

function sentence(s: string): string {
  const t = s.toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

function shortDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

/** C7: the agent's proposals for the signed-in professor (or department admin). Real API only. */
export function EscalationsSlot({ refreshKey = 0, onDecided }: { refreshKey?: number; onDecided?: () => Promise<void> }) {
  // refreshKey: reload after a change elsewhere on the dashboard (a deleted team's proposals end).
  // onDecided: an approved proposal changes budgets, keys or pods, so the rest of the page reloads.
  const { data, error, reload } = useAsync(() => listEscalations(), [refreshKey]);
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState<{ id: string; text: string } | null>(null);
  const [rejecting, setRejecting] = useState<Escalation | null>(null);
  const [historySize, setHistorySize] = useState<number>(HISTORY_SIZES[0]);

  const approve = async (e: Escalation) => {
    setBusy(e.id);
    setFailed(null);
    try {
      await approveEscalation(e.id);
    } catch (err) {
      setFailed({ id: e.id, text: err instanceof Error ? err.message : "Couldn't approve" });
    } finally {
      setBusy(null);
      await reload();
      await onDecided?.();
    }
  };

  const pending = (data ?? []).filter((e) => e.status === "pending");
  const allDecided = (data ?? []).filter((e) => e.status !== "pending");
  const decided = allDecided.slice(0, historySize);

  return (
    <section className="group" aria-labelledby="h-alerts">
      <div className="group-head">
        <div className="group-title">
          {/* Not "agent": the review is a workflow (rules in code decide, the model writes the text);
              the agent is the chat analyst (docs/agent_vs_workflow.md). */}
          <h2 id="h-alerts">Budget assistant</h2>
          <span className="muted">Its suggestions that need your decision</span>
        </div>
        {pending.length > 0 && <Tag tone="low">{pending.length} waiting</Tag>}
      </div>

      {error && !data && <Notice kind="error">Couldn't load the alerts: {error.message}</Notice>}
      {data && pending.length === 0 && <p className="panel-empty">No alerts right now.</p>}

      {pending.map((e) => (
        <div key={e.id} className="item">
          <div className="row">
            <div className="grow">
              <div className="item-title">{TITLE[e.kind]}</div>
              <div className="item-meta">Suggested {shortDate(e.created_at)}</div>
            </div>
            {e.kind === NOTICE_KIND ? (
              <Button size="sm" variant="primary" busy={busy === e.id} onClick={() => approve(e)}>Acknowledge</Button>
            ) : (
              <>
                <Button size="sm" variant="primary" busy={busy === e.id} onClick={() => approve(e)}>Approve</Button>
                <Button size="sm" onClick={() => setRejecting(e)}>Reject</Button>
              </>
            )}
          </div>
          <dl className="evidence">
            {parseReason(e.reason).map((l, i) => (
              <div key={i}>
                {l.label && <dt>{l.label}</dt>}
                <dd>{l.text}</dd>
              </div>
            ))}
          </dl>
          {failed?.id === e.id && <Notice kind="error">{failed.text}</Notice>}
        </div>
      ))}

      {decided.length > 0 && (
        <>
          <div className="decisions-head">
            <h3 className="muted">Recent decisions</h3>
            {allDecided.length > HISTORY_SIZES[0] && (
              <div className="segmented" role="group" aria-label="How many recent decisions">
                {HISTORY_SIZES.map((n) => (
                  <button key={n} type="button" aria-pressed={n === historySize} onClick={() => setHistorySize(n)}>
                    Last {n}
                  </button>
                ))}
              </div>
            )}
          </div>
          {decided.map((e) => (
            <div key={e.id} className="item">
              <div className="row">
                <div className="grow">
                  <div className="item-title">{TITLE[e.kind]}</div>
                  <div className="item-meta">
                    {e.decided_at ? shortDate(e.decided_at) : shortDate(e.created_at)}
                    {e.note && ` · "${e.note}"`}
                  </div>
                </div>
                <Tag tone={e.status === "approved" ? "ok" : e.status === "failed" ? "out" : undefined}>
                  {decidedText(e)}
                </Tag>
              </div>
              {e.status === "failed" && typeof e.result?.error === "string" && (
                <Notice kind="error">{e.result.error}</Notice>
              )}
            </div>
          ))}
        </>
      )}

      <RejectEscalationModal
        escalation={rejecting}
        onClose={() => setRejecting(null)}
        onDone={async () => {
          setRejecting(null);
          await reload();
          await onDecided?.(); // Recent activity and the proposal counts change too
        }}
      />
    </section>
  );
}

function RejectEscalationModal({
  escalation,
  onClose,
  onDone,
}: {
  escalation: Escalation | null; // null = closed
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!escalation) return null;

  const reject = async () => {
    setBusy(true);
    setError(null);
    try {
      await rejectEscalation(escalation.id, note.trim());
      setNote("");
      await onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't reject the alert");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      title={`Reject: ${TITLE[escalation.kind]}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" busy={busy} onClick={reject}>Reject</Button>
        </>
      }
    >
      {error && <Notice kind="error">{error}</Notice>}
      <div className="field">
        <label htmlFor="reject-note">Note</label>
        <textarea id="reject-note" className="textarea" maxLength={2000} value={note}
          onChange={(e) => setNote(e.target.value)} placeholder="Why not? (optional)" />
        <span className="hint">Nothing is changed. Your note is kept with the decision.</span>
      </div>
    </Modal>
  );
}
