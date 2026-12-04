import { useEffect, useState } from "react";

import { Button, Modal, Notice } from "../../../components/ui";
import { createGroup, renameGroup } from "../../../lib/api/endpoints";
import type { Group } from "../../../lib/api/types";

/** A5: create a team, or rename one (when `group` is given). Names are unique among his teams. */
export function TeamNameModal({
  open,
  group = null,
  onClose,
  onDone,
}: {
  open: boolean;
  group?: Group | null;
  onClose: () => void;
  onDone: (team: Group) => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setName(group?.name ?? "");
      setError(null);
    }
  }, [open, group]);

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const team = group ? await renameGroup(group.id, name.trim()) : await createGroup(name.trim());
      await onDone(team);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save the team");
    } finally {
      setBusy(false);
    }
  };

  const unchanged = !!group && name.trim() === group.name;
  return (
    <Modal
      open={open}
      title={group ? `Rename ${group.name}` : "New team"}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!name.trim() || unchanged} onClick={save}>
            {group ? "Rename" : "Create team"}
          </Button>
        </>
      }
    >
      <div className="field">
        <label htmlFor="team-name">Team name</label>
        <input id="team-name" className="input" value={name} maxLength={200}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && name.trim() && !unchanged && !busy) void save(); }}
          placeholder="FYP Team 3" />
        {!group && (
          <span className="hint">Then give it a monthly budget and add its students from the team's card.</span>
        )}
      </div>
      {error && <Notice kind="error">{error}</Notice>}
    </Modal>
  );
}
