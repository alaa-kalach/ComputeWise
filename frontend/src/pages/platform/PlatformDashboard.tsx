import { useEffect, useState } from "react";

import { Button, Flash, Loading, Modal, Notice, Tag } from "../../components/ui";
import {
  addDepartmentAdmin, createDepartment, deleteDepartment, listDepartments, removeDepartmentAdmin, renameDepartment,
  resendAdminInvite,
} from "../../lib/api/endpoints";
import type { DepartmentAdminPerson, PlatformDepartment } from "../../lib/api/types";
import { useAsync } from "../../lib/useAsync";
import { RowMenu, type MenuItem } from "../professor/RowMenu";

/** Task 30: the platform admin enrolls departments and invites their first admin.
 *  He sees each department's name and admins, never its professors, teams, budgets or spend.
 *  He can rename a department, and delete one only while it is empty (no professors ever, no
 *  accounts of its own): after that its budgets and billing history depend on it. */
export function PlatformDashboard() {
  // Refreshes in the background like the other dashboards, so "Invited" goes away soon after
  // the admin sets his password and signs in, without reloading the page.
  const { data, error, loading, reload } = useAsync(() => listDepartments(), [], { refreshEveryMs: 30_000 });
  const [creating, setCreating] = useState(false);
  const [addingTo, setAddingTo] = useState<PlatformDepartment | null>(null);
  const [renaming, setRenaming] = useState<PlatformDepartment | null>(null);
  const [deleting, setDeleting] = useState<PlatformDepartment | null>(null);
  const [removing, setRemoving] = useState<{ dept: PlatformDepartment; admin: DepartmentAdminPerson } | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [resending, setResending] = useState<string | null>(null); // user_id

  if (error && !data) return <Notice kind="error">Couldn't load the departments: {error.message}</Notice>;
  if (!data) return <Loading what="the departments" />;

  // invited=false means either "he already has an account" or "the email couldn't be sent";
  // signed_in tells them apart.
  const invitedText = (who: string, invited: boolean, signedIn: boolean) =>
    invited
      ? `An invite to sign in was sent to ${who}.`
      : signedIn
        ? `${who} already has an account and can sign in now.`
        : `No invite email went out to ${who}. Use Resend invite next to their name.`;

  const clearNotes = () => {
    setNote(null);
    setProblem(null);
  };

  const resend = async (d: PlatformDepartment, a: DepartmentAdminPerson) => {
    clearNotes();
    setResending(a.user_id);
    try {
      const r = await resendAdminInvite(d.id, a.user_id);
      setNote(`A new sign-in link was sent to ${r.email}.`);
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "The invite couldn't be sent");
    } finally {
      setResending(null);
    }
    await reload();
  };

  const menuItems = (d: PlatformDepartment): MenuItem[] => [
    { label: "Rename", onSelect: () => (clearNotes(), setRenaming(d)) },
    ...(d.deletable ? [{ label: "Delete", danger: true, onSelect: () => (clearNotes(), setDeleting(d)) }] : []),
  ];

  return (
    <>
      <div className="hero-band">
        <section className="hero hero-row" aria-busy={loading}>
          <div>
            <h1>Departments</h1>
            <p>
              {data.length} department{data.length === 1 ? "" : "s"} · each department admin manages his own
              professors and billing
            </p>
          </div>
          <Button className="btn-onbrand" onClick={() => (clearNotes(), setCreating(true))}>
            New department
          </Button>
        </section>
      </div>

      {(note || problem) && (
        <div className="notices">
          <Flash text={note} onClose={() => setNote(null)} />
          {problem && <Notice kind="error" onClose={() => setProblem(null)}>{problem}</Notice>}
        </div>
      )}

      <section className="group" aria-labelledby="h-departments">
        <div className="group-head">
          <div className="group-title">
            <h2 id="h-departments">Enrolled departments</h2>
            <span className="muted">Who runs each one</span>
          </div>
        </div>
        {data.length === 0 ? (
          <p className="panel-empty">No departments yet. Create one and invite its admin.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Department</th>
                  <th scope="col">Admins</th>
                  <th scope="col" className="num">Professors</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {data.map((d) => (
                  <tr key={d.id}>
                    <th scope="row">
                      <div className="item-title">{d.name}</div>
                      <div className="item-meta">Since {new Date(d.created_at).toLocaleDateString("en-US", { month: "short", year: "numeric" })}</div>
                    </th>
                    <td>
                      {d.admins.map((a) => (
                        <div key={a.user_id} className="admin-line">
                          {a.name} <span className="item-meta">{a.email}</span>{" "}
                          {!a.signed_in && <Tag tone="low">Invited</Tag>}
                          {!a.signed_in && (
                            <Button size="sm" variant="quiet" busy={resending === a.user_id}
                              aria-label={`Resend the invite to ${a.name}`} onClick={() => resend(d, a)}>
                              Resend invite
                            </Button>
                          )}
                          {d.admins.length > 1 && (
                            <Button size="sm" variant="quiet" aria-label={`Remove ${a.name} as admin of ${d.name}`}
                              onClick={() => (clearNotes(), setRemoving({ dept: d, admin: a }))}>
                              Remove
                            </Button>
                          )}
                        </div>
                      ))}
                    </td>
                    <td className="num">{d.professor_count}</td>
                    <td className="actions">
                      <Button size="sm" onClick={() => (clearNotes(), setAddingTo(d))} aria-label={`Add an admin to ${d.name}`}>
                        Add admin
                      </Button>
                      <RowMenu label={`More for ${d.name}`} items={menuItems(d)} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <PersonModal
        open={creating}
        title="New department"
        intro="The admin you name gets an invite to sign in. He then adds the department's professors himself."
        withDepartmentName
        submitLabel="Create department"
        onClose={() => setCreating(false)}
        onSubmit={async ({ department, name, email }) => {
          const d = await createDepartment(department, { email, name });
          setCreating(false);
          setNote(`${d.name} was created. ${invitedText(d.admins[0]?.email ?? email, d.invited, d.admins[0]?.signed_in ?? false)}`);
          await reload();
        }}
      />

      <PersonModal
        open={addingTo !== null}
        title={`Add an admin to ${addingTo?.name ?? ""}`}
        intro="Useful when the first admin leaves or needs help. Both admins manage the same department."
        submitLabel="Add admin"
        onClose={() => setAddingTo(null)}
        onSubmit={async ({ name, email }) => {
          if (!addingTo) return;
          const a = await addDepartmentAdmin(addingTo.id, email, name);
          setAddingTo(null);
          setNote(`${a.name} is now an admin of ${addingTo.name}. ${invitedText(a.email, a.invited, a.signed_in)}`);
          await reload();
        }}
      />

      <RemoveAdminModal
        target={removing}
        onClose={() => setRemoving(null)}
        onRemoved={async (name, dept) => {
          setRemoving(null);
          setNote(`${name} is no longer an admin of ${dept}.`);
          await reload();
        }}
      />

      <RenameModal
        department={renaming}
        onClose={() => setRenaming(null)}
        onSaved={async (from, to) => {
          setRenaming(null);
          if (from !== to) setNote(`${from} is now called ${to}.`);
          await reload();
        }}
      />

      <DeleteModal
        department={deleting}
        onClose={() => setDeleting(null)}
        onDeleted={async (name) => {
          setDeleting(null);
          setNote(`${name} was deleted.`);
          await reload();
        }}
      />
    </>
  );
}

/** Takes the admin role away (he left, or was added by mistake). His account stays, since he may
 *  hold other roles. Only offered while the department has another admin. */
function RemoveAdminModal({
  target, onClose, onRemoved,
}: {
  target: { dept: PlatformDepartment; admin: DepartmentAdminPerson } | null;
  onClose: () => void;
  onRemoved: (name: string, dept: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (target) setError(null);
  }, [target]);

  const remove = async () => {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      await removeDepartmentAdmin(target.dept.id, target.admin.user_id);
      await onRemoved(target.admin.name, target.dept.name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={target !== null}
      title={`Remove ${target?.admin.name ?? ""}?`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" busy={busy} onClick={remove}>Remove admin</Button>
        </>
      }
    >
      <p>
        {target?.admin.name} will no longer manage {target?.dept.name}: its professors, budgets, accounts and
        billing. Their account itself stays, so any other role they have keeps working. You can add them back later.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
    </Modal>
  );
}

/** Rename keeps the department's id, admins and history; only the name changes. */
function RenameModal({
  department, onClose, onSaved,
}: {
  department: PlatformDepartment | null;
  onClose: () => void;
  onSaved: (from: string, to: string) => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (department) {
      setName(department.name);
      setError(null);
    }
  }, [department]);

  const save = async () => {
    if (!department) return;
    setBusy(true);
    setError(null);
    try {
      const d = await renameDepartment(department.id, name.trim());
      await onSaved(department.name, d.name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={department !== null}
      title={`Rename ${department?.name ?? ""}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!name.trim()} onClick={save}>Save name</Button>
        </>
      }
    >
      <p>The admins, professors and billing history stay as they are. Only the name changes.</p>
      <div className="field">
        <label htmlFor="rename-dept">Department name</label>
        <input id="rename-dept" className="input" value={name} maxLength={200}
          onChange={(e) => setName(e.target.value)} />
      </div>
      {error && <Notice kind="error">{error}</Notice>}
    </Modal>
  );
}

/** Only offered for an empty department, so there is nothing to lose but its admins' role. */
function DeleteModal({
  department, onClose, onDeleted,
}: {
  department: PlatformDepartment | null;
  onClose: () => void;
  onDeleted: (name: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (department) setError(null);
  }, [department]);

  const remove = async () => {
    if (!department) return;
    setBusy(true);
    setError(null);
    try {
      await deleteDepartment(department.id);
      await onDeleted(department.name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work");
    } finally {
      setBusy(false);
    }
  };

  const admins = department?.admins.map((a) => a.name).join(", ") ?? "";
  return (
    <Modal
      open={department !== null}
      title={`Delete ${department?.name ?? ""}?`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" busy={busy} onClick={remove}>Delete department</Button>
        </>
      }
    >
      <p>
        This department has no professors and no accounts, so nothing else is lost.
        {admins && <> {admins} will no longer be {department && department.admins.length > 1 ? "admins" : "an admin"} of it.</>}{" "}
        This can't be undone.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
    </Modal>
  );
}

interface PersonForm {
  department: string;
  name: string;
  email: string;
}

/** One form for both actions: a new department with its first admin, or another admin. */
function PersonModal({
  open, title, intro, submitLabel, withDepartmentName = false, onClose, onSubmit,
}: {
  open: boolean;
  title: string;
  intro: string;
  submitLabel: string;
  withDepartmentName?: boolean;
  onClose: () => void;
  onSubmit: (form: PersonForm) => Promise<void>;
}) {
  const [form, setForm] = useState<PersonForm>({ department: "", name: "", email: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setForm({ department: "", name: "", email: "" });
      setError(null);
    }
  }, [open]);

  const ready = form.name.trim() && form.email.trim() && (!withDepartmentName || form.department.trim());
  const set = (k: keyof PersonForm) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await onSubmit({ department: form.department.trim(), name: form.name.trim(), email: form.email.trim() });
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      title={title}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!ready} onClick={save}>{submitLabel}</Button>
        </>
      }
    >
      <p>{intro}</p>
      {withDepartmentName && (
        <div className="field">
          <label htmlFor="dept-name">Department name</label>
          <input id="dept-name" className="input" value={form.department} maxLength={200}
            onChange={set("department")} placeholder="Electrical Engineering" />
        </div>
      )}
      <div className="field">
        <label htmlFor="admin-name">Admin's name</label>
        <input id="admin-name" className="input" value={form.name} maxLength={200}
          onChange={set("name")} placeholder="Dr. Hala Mansour" />
      </div>
      <div className="field">
        <label htmlFor="admin-email">Admin's university email</label>
        <input id="admin-email" className="input" type="email" value={form.email} maxLength={320}
          onChange={set("email")} placeholder="hala.mansour@ee.example.edu" />
        <span className="hint">Someone new gets an invite to sign in.</span>
      </div>
      {error && <Notice kind="error">{error}</Notice>}
    </Modal>
  );
}