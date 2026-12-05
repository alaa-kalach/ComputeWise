import { useEffect, useState } from "react";

import { Button, Modal, Notice, Tag } from "../../../components/ui";
import {
  addMember, getGroup, listMemberBudgets, removeMember, setMemberLimit, setMemberStatus,
} from "../../../lib/api/endpoints";
import type { Group, Money } from "../../../lib/api/types";
import { usd } from "../../../lib/money";
import { useAsync } from "../../../lib/useAsync";

/** Tell the professor what happened to the invite email, so a failed one isn't silent. */
function inviteNote(r: { name: string; email: string; new_user: boolean; invited: boolean }) {
  if (!r.new_user) {
    return { kind: "info" as const, text: `${r.name} already had an account, so no email was sent: they can sign in as usual.` };
  }
  if (r.invited) {
    return { kind: "info" as const, text: `${r.name} was added, and an invite was emailed to ${r.email} to set a password.` };
  }
  return {
    kind: "warning" as const,
    text: `${r.name} was added, but the invite email to ${r.email} couldn't be sent, so they can't sign in yet. `
      + "Ask your department admin to check the email setup and send the invite again.",
  };
}

export function MembersModal({
  open,
  group,
  teamRemaining,
  onClose,
  onChange,
}: {
  open: boolean;
  group: Group;
  /** What the whole team has left this month. A student's own limit is a ceiling inside the
   *  team budget, not extra money (D9): he can never spend more than this. */
  teamRemaining?: Money;
  onClose: () => void;
  onChange: () => Promise<void>;
}) {
  const teamLeft = teamRemaining === undefined ? null : Math.max(0, Number(teamRemaining));
  // `where` = the student's user_id, or "add" for the add form: the error shows there.
  const [error, setError] = useState<{ where: string; text: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [limit, setLimit] = useState("");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  // What happened to the invite email after the last add (the backend only sends one to a new person).
  const [added, setAdded] = useState<{ kind: "info" | "warning"; text: string } | null>(null);
  // After saving a limit the team can't cover in full: says what the student can really spend.
  const [savedNote, setSavedNote] = useState<{ where: string; text: string } | null>(null);

  // Each opening starts clean: messages, errors and half-typed input from last time are gone.
  useEffect(() => {
    if (!open) {
      setError(null);
      setEditing(null);
      setEmail("");
      setName("");
      setAdded(null);
      setSavedNote(null);
    }
  }, [open]);

  const { data, reload } = useAsync(async () => {
    if (!open) return null;
    const [detail, budgets] = await Promise.all([getGroup(group.id), listMemberBudgets(group.id)]);
    return detail.members.map((mem) => ({ ...mem, budget: budgets.find((b) => b.user_id === mem.user_id) ?? null }));
  }, [open, group.id]);

  const run = async (where: string, id: string, action: () => Promise<unknown>) => {
    setBusy(id);
    setError(null);
    try {
      await action();
      await Promise.all([reload(), onChange()]);
      return true;
    } catch (e) {
      setError({ where, text: e instanceof Error ? e.message : "Something went wrong" });
      return false;
    } finally {
      setBusy(null);
    }
  };

  const add = async () => {
    setAdded(null);
    let result: Awaited<ReturnType<typeof addMember>> | null = null;
    const ok = await run("add", "add", async () => {
      result = await addMember(group.id, email.trim(), name.trim() || undefined);
    });
    if (ok && result) {
      setAdded(inviteNote(result));
      setEmail("");
      setName("");
    }
  };

  const saveLimit = async (userId: string, value: string | null, saved: string, who: string, spent: string) => {
    setSavedNote(null);
    const ok = await run(userId, `limit-${userId}`, () => setMemberLimit(group.id, userId, value));
    if (!ok) {
      setLimit(saved); // refused: show the limit that's actually saved
      return;
    }
    setEditing(null);
    if (value !== null && teamLeft !== null && Number(value) - Number(spent) > teamLeft) {
      setSavedNote({
        where: userId,
        text: `Saved. ${group.name} has only ${usd(String(teamLeft))} left this month, so ${who} can spend at most `
          + "that until the team is topped up.",
      });
    }
  };

  const errorAt = (where: string) =>
    error?.where === where ? <Notice kind="error">{error.text}</Notice> : null;

  return (
    <Modal open={open} title={`Members of ${group.name}`} onClose={onClose}>
      {!data ? (
        <p className="panel-empty">Loading members…</p>
      ) : data.length === 0 ? (
        <p className="panel-empty">No students yet. Add one below.</p>
      ) : (
        data.map((m) => {
          const suspended = m.status === "suspended";
          const saved = m.budget?.limit ? String(Number(m.budget.limit.funded)) : "";
          return (
            <div key={m.user_id} className="item">
              <div className="row">
                <div className="grow">
                  <div className="item-title">{m.name}</div>
                  <div className="item-meta">
                    {m.email} · spent {usd(m.budget?.spent ?? "0")} this month ·{" "}
                    {m.budget?.limit
                      ? `own limit: ${usd(m.budget.limit.remaining)} left of ${usd(m.budget.limit.funded)}`
                      : "shares the team budget"}
                  </div>
                  {m.budget?.limit && teamLeft !== null && teamLeft < Number(m.budget.limit.remaining) && (
                    <div className="item-meta member-cap">
                      Can spend {usd(String(teamLeft))} now: the team has only that left this month.
                    </div>
                  )}
                </div>
                {suspended && <Tag tone="out">Suspended</Tag>}
              </div>

              {editing === m.user_id ? (
                <div className="row">
                  <input className="input" type="number" min="0" step="0.01" value={limit}
                    onChange={(e) => setLimit(e.target.value)} aria-label="Monthly limit (USD)" style={{ maxWidth: 160 }} />
                  <Button size="sm" variant="primary" disabled={limit === ""} busy={busy === `limit-${m.user_id}`}
                    onClick={() => saveLimit(m.user_id, limit, saved, m.name, m.budget?.spent ?? "0")}>Save</Button>
                  <Button size="sm" onClick={() => { setEditing(null); setError(null); }}>Cancel</Button>
                  {m.budget?.limit && (
                    <Button size="sm" variant="quiet" onClick={() => saveLimit(m.user_id, null, saved, m.name, m.budget?.spent ?? "0")}>
                      Remove limit
                    </Button>
                  )}
                </div>
              ) : (
                <div className="row">
                  <Button size="sm" onClick={() => {
                    setEditing(m.user_id);
                    setError(null);
                    setLimit(saved);
                  }}>
                    {m.budget?.limit ? "Change limit" : "Set limit"}
                  </Button>
                  <Button size="sm" busy={busy === `status-${m.user_id}`}
                    onClick={() => run(m.user_id, `status-${m.user_id}`, () =>
                      setMemberStatus(group.id, m.user_id, suspended ? "active" : "suspended"))}>
                    {suspended ? "Reactivate" : "Suspend"}
                  </Button>
                  <Button size="sm" variant="danger" busy={busy === `remove-${m.user_id}`}
                    onClick={() => run(m.user_id, `remove-${m.user_id}`, () => removeMember(group.id, m.user_id))}>
                    Remove
                  </Button>
                </div>
              )}

              {errorAt(m.user_id)}
              {savedNote?.where === m.user_id && <Notice kind="info">{savedNote.text}</Notice>}
            </div>
          );
        })
      )}

      <div className="item">
        <div className="item-title">Add a student</div>
        <div className="field">
          <label htmlFor="member-email">Email</label>
          <input id="member-email" className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="member-name">Name</label>
          <input id="member-name" className="input" value={name} onChange={(e) => setName(e.target.value)} />
          <span className="hint">Only needed if this person doesn't have an account yet; they'll get an invite email.</span>
        </div>
        {errorAt("add")}
        {added && <Notice kind={added.kind}>{added.text}</Notice>}
        <div className="row">
          <Button variant="primary" disabled={!email.trim()} busy={busy === "add"} onClick={add}>Add</Button>
        </div>
      </div>
    </Modal>
  );
}