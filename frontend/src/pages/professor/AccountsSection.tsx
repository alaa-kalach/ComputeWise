import { useState } from "react";

import { Button, Flash, IconGpu, IconModels, Loading, Notice, Tag } from "../../components/ui";
import { listBindings, listCredentials, revokeCredential, setBinding } from "../../lib/api/endpoints";
import type { Binding, Credential, Provider } from "../../lib/api/types";
import { usd } from "../../lib/money";
import { useAsync } from "../../lib/useAsync";
import { AddCredentialModal } from "../department/modals/AddCredentialModal";
import { ConfirmModal } from "./modals/ConfirmModal";

const PROVIDERS: { id: Provider; name: string; what: string }[] = [
  { id: "openrouter", name: "OpenRouter", what: "students' model keys" },
  { id: "runpod", name: "RunPod", what: "students' GPU pods" },
];

/** An account this professor may use for a platform: his own, or a department one granted to him. */
export interface Option {
  credential: Credential;
  own: boolean;
  ceiling: string | null; // the department's ceiling on his grant; null = none (or his own account)
}

export function optionsFor(credentials: Credential[], provider: Provider, professorId: string): Option[] {
  const out: Option[] = [];
  for (const c of credentials) {
    if (c.provider !== provider || c.status !== "active") continue;
    if (c.owner_type === "professor" && c.owner_id === professorId) {
      out.push({ credential: c, own: true, ceiling: null });
      continue;
    }
    const grant = c.grants.find((g) => g.professor_id === professorId && g.status === "active");
    if (c.owner_type === "department" && grant) out.push({ credential: c, own: false, ceiling: grant.ceiling_usd });
  }
  return out;
}

function whoPays(o: Option): string {
  if (o.own) return "Your own account: you pay the provider directly";
  return o.ceiling ? `Department account: billed to you, up to ${usd(o.ceiling)}` : "Department account: billed to you, no ceiling";
}

type Pending =
  | { kind: "switch"; provider: Provider; to: Option }
  | { kind: "revoke"; credential: Credential }
  | null;

/** The professor's provider accounts: which one his teams use for each platform (his own or one
 *  the department granted him), adding his own, and revoking it. The keys are never shown. */
export function AccountsSection({ professorId, onChange }: { professorId: string; onChange: () => Promise<void> }) {
  const { data, error, reload } = useAsync(async () => {
    const [credentials, bindings] = await Promise.all([listCredentials(), listBindings()]);
    return { credentials, bindings };
  }, [professorId]);
  const [adding, setAdding] = useState(false);
  const [pending, setPending] = useState<Pending>(null);
  const [note, setNote] = useState<string | null>(null);

  const refresh = async () => {
    await reload();
    await onChange();
  };

  return (
    <section className="prof-section" aria-labelledby="h-accounts">
      <div className="prof-section-head">
        <div>
          <h2 id="h-accounts">Your accounts</h2>
          <p className="muted">Which provider account your teams' new keys and pods come from</p>
        </div>
        <Button onClick={() => (setNote(null), setAdding(true))}>Add your own account</Button>
      </div>

      <Flash text={note} onClose={() => setNote(null)} />
      {error && !data && <Notice kind="error">Couldn't load your accounts: {error.message}</Notice>}
      {!data && !error && <Loading what="your accounts" />}

      {data && (
        <div className="columns">
          {PROVIDERS.map((p) => (
            <ProviderPanel key={p.id} provider={p} professorId={professorId}
              credentials={data.credentials} binding={data.bindings.find((b) => b.provider === p.id) ?? null}
              onSwitch={(to) => (setNote(null), setPending({ kind: "switch", provider: p.id, to }))}
              onRevoke={(credential) => (setNote(null), setPending({ kind: "revoke", credential }))} />
          ))}
        </div>
      )}
      <p className="item-meta">
        Switching only changes where new keys and pods come from. Keys and pods already issued stay on the account
        they came from.
      </p>

      <AddCredentialModal owner="professor" open={adding} onClose={() => setAdding(false)}
        onDone={async (label) => {
          setAdding(false);
          setNote(`${label} was added. If you had no account for that platform, your teams use it now; otherwise choose it below.`);
          await refresh();
        }} />

      <ConfirmModal
        open={pending !== null}
        title={pending?.kind === "switch" ? `Use ${pending.to.credential.label}?` : `Revoke ${pending?.kind === "revoke" ? pending.credential.label : ""}?`}
        confirmLabel={pending?.kind === "switch" ? "Switch account" : "Revoke account"}
        onCancel={() => setPending(null)}
        onConfirm={async () => {
          if (!pending) return;
          if (pending.kind === "switch") {
            await setBinding(pending.provider, pending.to.credential.id);
            setNote(`Your teams' new ${pending.provider === "openrouter" ? "keys" : "pods"} now come from ${pending.to.credential.label}.`);
          } else {
            await revokeCredential(pending.credential.id);
            setNote(`${pending.credential.label} was revoked.`);
          }
          setPending(null);
          await refresh();
        }}
      >
        {pending?.kind === "switch" ? (
          <>
            <p>{whoPays(pending.to)}.</p>
            <p>
              New {pending.provider === "openrouter" ? "keys" : "pods"} for all your teams come from this account.
              The ones already issued stay where they are until they end.
            </p>
          </>
        ) : (
          <p>
            Every key issued under this account is disabled and its running pods are stopped, in all your teams. This
            can't be undone; you would add the account again.
          </p>
        )}
      </ConfirmModal>
    </section>
  );
}

function ProviderPanel({
  provider,
  professorId,
  credentials,
  binding,
  onSwitch,
  onRevoke,
}: {
  provider: (typeof PROVIDERS)[number];
  professorId: string;
  credentials: Credential[];
  binding: Binding | null;
  onSwitch: (to: Option) => void;
  onRevoke: (c: Credential) => void;
}) {
  const options = optionsFor(credentials, provider.id, professorId);
  const current = options.find((o) => o.credential.id === binding?.credential_id) ?? null;
  const others = options.filter((o) => o !== current);

  return (
    <div className="panel">
      <h3>
        <span className="panel-icon">{provider.id === "openrouter" ? <IconModels /> : <IconGpu />}</span>
        <span className="grow">{provider.name}</span>
        {current ? <Tag tone="ok">In use</Tag> : <Tag tone="out">No account</Tag>}
      </h3>
      <p className="muted">Used for your {provider.what}</p>
      <div className="panel-body">
        {current ? (
          <div className="item">
            <div className="item-title">{current.credential.label}</div>
            <div className="item-meta">{whoPays(current)}</div>
          </div>
        ) : (
          <p className="panel-empty">
            Your teams have no {provider.name} account, so students can't get new {provider.id === "openrouter" ? "keys" : "pods"}.
            {options.length === 0 ? " Add your own, or ask the department to grant you one." : " Choose one below."}
          </p>
        )}
        {others.map((o) => (
          <div key={o.credential.id} className="item">
            <div className="row">
              <div className="grow">
                <div className="item-title">{o.credential.label}</div>
                <div className="item-meta">{whoPays(o)}</div>
              </div>
              <Button size="sm" onClick={() => onSwitch(o)} aria-label={`Use ${o.credential.label}`}>Use this</Button>
            </div>
          </div>
        ))}
        {options.filter((o) => o.own).map((o) => (
          <div key={`revoke-${o.credential.id}`} className="row">
            <span className="grow item-meta">{o.credential.label} is yours · the key is never shown</span>
            <Button size="sm" variant="quiet" onClick={() => onRevoke(o.credential)} aria-label={`Revoke ${o.credential.label}`}>
              Revoke
            </Button>
          </div>
        ))}
      </div>
    </div>
  );
}
