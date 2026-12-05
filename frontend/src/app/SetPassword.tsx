// Shown after someone opens an invite or password-reset email: the link signed them in, but
// they have no password yet (invite) or forgot it (reset). Nothing else is shown until they
// choose one, so they can sign in again next time.

import { useState, type FormEvent } from "react";

import { BrandMark, Button, Notice, PasswordInput } from "../components/ui";
import { useAuth } from "../lib/auth";
import { SignInHero } from "./SignIn";

const MIN_LENGTH = 8;
// The symbols Supabase counts when its "required characters" setting includes symbols.
const SYMBOLS = "!@#$%^&*()_+-=[]{};'\\:\"|<>?,./`~";

/** What a new password still lacks, as short phrases ("a digit"); empty when it is fine. */
export function passwordProblems(password: string): string[] {
  const missing: string[] = [];
  if (password.length < MIN_LENGTH) missing.push(`at least ${MIN_LENGTH} characters`);
  if (!/[A-Za-z]/.test(password)) missing.push("a letter");
  if (!/[0-9]/.test(password)) missing.push("a digit");
  if (![...password].some((c) => SYMBOLS.includes(c))) missing.push("a symbol");
  return missing;
}

function listOf(items: string[]): string {
  return items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

export function SetPassword() {
  const { me, passwordSetup, setNewPassword, signOut } = useAuth();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const invite = passwordSetup === "invite";

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const missing = passwordProblems(password);
    if (missing.length) return setError(`Your password needs ${listOf(missing)}.`);
    if (password !== confirm) return setError("The two passwords don't match.");
    setBusy(true);
    setError(await setNewPassword(password));
    setBusy(false);
  };

  return (
    <main className="signin">
      <SignInHero />
      <section className="signin-side">
        <div className="signin-card">
          <div className="signin-title">
            <BrandMark />
            <div>
              <h2>{invite ? "Welcome" : "New password"}</h2>
              <p className="signin-sub">
                {invite ? `Choose a password to finish setting up your account` : "Choose a new password"}
              </p>
            </div>
          </div>
          <form onSubmit={submit}>
            {error && <Notice kind="error">{error}</Notice>}
            <p className="signin-account">
              Signed in as <b>{me?.name}</b> ({me?.email})
            </p>
            <div className="field">
              <label htmlFor="new-password">{invite ? "Password" : "New password"}</label>
              <PasswordInput id="new-password" autoComplete="new-password" required value={password} onChange={setPassword} />
              <span className="hint">
                At least {MIN_LENGTH} characters, with a letter, a digit and a symbol (like ! @ # - _).
              </span>
            </div>
            <div className="field">
              <label htmlFor="confirm-password">Type it again</label>
              <PasswordInput id="confirm-password" autoComplete="new-password" required value={confirm} onChange={setConfirm} />
            </div>
            <Button type="submit" variant="primary" busy={busy}>
              Save password
            </Button>
            <p className="signin-help">
              Not you?{" "}
              <button type="button" className="linklike" onClick={() => void signOut()}>
                Sign out
              </button>
            </p>
          </form>
        </div>
      </section>
    </main>
  );
}
