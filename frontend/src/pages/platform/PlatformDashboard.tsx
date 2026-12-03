import { useEffect, useState } from "react";

import { Button, Loading, Modal, Notice, Tag } from "../../components/ui";
import { addDepartmentAdmin, createDepartment, listDepartments } from "../../lib/api/endpoints";
import type { PlatformDepartment } from "../../lib/api/types";
import { useAsync } from "../../lib/useAsync";

/** Task 30: the platform admin enrolls departments and invites their first admin.
 *  He sees each department's name and admins, never its professors, teams, budgets or spend. */
export function PlatformDashboard() {
  // Refreshes in the background like the other dashboards, so "Invited" goes away soon after
  // the admin sets his password and signs in, without reloading the page.
  const { data, error, loading, reload } = useAsync(() => listDepartments(), [], { refreshEveryMs: 30_000 });
  const [creating, setCreating] = useState(false);
  const [addingTo, setAddingTo] = useState<PlatformDepartment | null>(null);
  const [note, setNote] = useState<string | null>(null);

  if (error && !data) return <Notice kind="error">Couldn't load the departments: {error.message}</Notice>;
  if (!data) return <Loading what="the departments" />;

  const invitedText = (who: string, invited: boolean) =>
    invited ? `An invite to sign in was sent to ${who}.` : `${who} already has an account and can sign in now.`;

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
          <Button className="btn-onbrand" onClick={() => (setNote(null), setCreating(true))}>
            New department
          </Button>
        </section>
      </div>

      {note && (
        <div className="notices">
          <Notice kind="info">{note}</Notice>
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
                        <div key={a.user_id}>
                          {a.name} <span className="item-meta">{a.email}</span>{" "}
                          {!a.signed_in && <Tag tone="low">Invited</Tag>}
                        </div>
                      ))}
                    </td>
                    <td className="num">{d.professor_count}</td>
                    <td className="actions">
                      <Button size="sm" onClick={() => (setNote(null), setAddingTo(d))} aria-label={`Add an admin to ${d.name}`}>
                        Add admin
                      </Button>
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
          setNote(`${d.name} was created. ${invitedText(d.admins[0]?.email ?? email, d.invited)}`);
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
          setNote(`${a.name} is now an admin of ${addingTo.name}. ${invitedText(a.email, a.invited)}`);
          await reload();
        }}
      />
    </>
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