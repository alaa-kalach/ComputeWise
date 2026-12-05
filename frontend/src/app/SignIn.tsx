import { useState, type FormEvent } from "react";

import { BrandMark, Button, Notice, PasswordInput } from "../components/ui";
import { USE_MOCKS } from "../lib/api/client";
import { useAuth } from "../lib/auth";
import { PERSONAS } from "../mocks/world";

const ROLE_TEXT = { user: "Student", professor: "Professor", department_admin: "Department", platform_admin: "Platform" } as const;

const POINTS = [
  "Every team's AI models and GPUs, one budget",
  "Over budget? Keys are capped and pods stop, automatically",
  "AI flags the waste. You approve every action",
  "Ask the AI analyst anything about your spending",
];

function IconCheck() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round"
      strokeLinejoin="round" aria-hidden="true">
      <path d="M5 12.5l4.5 4.5L19 7.5" />
    </svg>
  );
}

/** The red panel on the left of the sign-in and set-password pages. */
export function SignInHero() {
  return (
    <section className="signin-hero">
      <div className="signin-name">ComputeWise</div>
      <div>
        <h1>
          Lab compute,
          <br />
          kept inside
          <br />
          the budget.
        </h1>
        <ul className="signin-points">
          {POINTS.map((point) => (
            <li key={point}>
              <IconCheck />
              {point}
            </li>
          ))}
        </ul>
      </div>
      {/* Spending climbs month by month and stops just under the limit: what the app does. */}
      <div className="signin-chart" aria-hidden="true">
        <div className="signin-limit">
          <span>Monthly limit</span>
        </div>
        {[22, 34, 41, 55, 63, 78, 86].map((h, i) => (
          <span key={i} className={i === 6 ? "bar last" : "bar"} style={{ height: `${h}%` }} />
        ))}
      </div>
    </section>
  );
}

/** "Forgot password?": ask for a reset link by email. The answer never says whether the
 *  email has an account. */
function ResetRequest({ initialEmail, onBack }: { initialEmail: string; onBack: () => void }) {
  const { sendPasswordReset } = useAuth();
  const [email, setEmail] = useState(initialEmail);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const err = await sendPasswordReset(email.trim());
    setBusy(false);
    if (err) setError(err);
    else setSentTo(email.trim());
  };

  return (
    <>
      <div className="signin-title">
        <BrandMark />
        <div>
          <h2>Reset password</h2>
          <p className="signin-sub">We'll email you a link to choose a new one</p>
        </div>
      </div>
      {sentTo ? (
        <div className="signin-sent">
          <Notice kind="info">
            If an account exists for <b>{sentTo}</b>, a link to reset the password is on its way. It works once;
            check your spam folder if it doesn't arrive in a few minutes.
          </Notice>
          <Button onClick={onBack}>Back to sign in</Button>
        </div>
      ) : (
        <form onSubmit={submit}>
          {error && <Notice kind="error">{error}</Notice>}
          <div className="field">
            <label htmlFor="reset-email">Email</label>
            <input id="reset-email" className="input" type="email" autoComplete="email" required placeholder="you@aub.edu.lb"
              value={email} onChange={(e) => setEmail(e.target.value)} />
          </div>
          <Button type="submit" variant="primary" busy={busy}>
            Send reset link
          </Button>
          <p className="signin-help">
            <button type="button" className="linklike" onClick={onBack}>
              Back to sign in
            </button>
          </p>
        </form>
      )}
    </>
  );
}

export function SignIn() {
  const { signIn, signInAs, error, notice } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [resetting, setResetting] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    await signIn(email.trim(), password);
    setBusy(false);
  };

  return (
    <main className="signin">
      <SignInHero />
      <section className="signin-side">
        <div className="signin-card">
          {resetting ? (
            <ResetRequest initialEmail={email} onBack={() => setResetting(false)} />
          ) : (
            <>
              <div className="signin-title">
                <BrandMark />
                <div>
                  <h2>Welcome back</h2>
                  <p className="signin-sub">Sign in to ComputeWise</p>
                </div>
              </div>
              {USE_MOCKS ? (
                <>
                  <p className="lede">Mock mode: pick someone from the seed data. Nothing here touches a real provider.</p>
                  {notice && <Notice kind="info">{notice}</Notice>}
                  {error && <Notice kind="error">{error}</Notice>}
                  <div className="personas">
                    {PERSONAS.map((p) => (
                      <button key={p.key} type="button" className="persona" onClick={() => signInAs(p.key)}>
                        <span className="name">{p.name}</span>
                        <span className="role">{p.roles.map((r) => ROLE_TEXT[r]).join(" + ")}</span>
                        <span className="blurb">{p.blurb}</span>
                      </button>
                    ))}
                  </div>
                </>
              ) : (
                <form onSubmit={submit}>
                  {notice && !error && <Notice kind="info">{notice}</Notice>}
                  {error && <Notice kind="error">{error}</Notice>}
                  <div className="field">
                    <label htmlFor="email">Email</label>
                    <input id="email" className="input" type="email" autoComplete="email" required placeholder="you@aub.edu.lb"
                      value={email} onChange={(e) => setEmail(e.target.value)} />
                  </div>
                  <div className="field">
                    <div className="signin-label-row">
                      <label htmlFor="password">Password</label>
                      <button type="button" className="linklike" onClick={() => setResetting(true)}>
                        Forgot password?
                      </button>
                    </div>
                    <PasswordInput id="password" required value={password} onChange={setPassword} />
                  </div>
                  <Button type="submit" variant="primary" busy={busy}>
                    Sign in
                  </Button>
                  <p className="signin-help">
                    No account yet? Ask your professor to add you. You'll get an email to set your password.
                  </p>
                </form>
              )}
            </>
          )}
        </div>
      </section>
    </main>
  );
}