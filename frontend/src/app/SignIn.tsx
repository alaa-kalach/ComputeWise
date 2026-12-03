import { useState, type FormEvent } from "react";

import { BrandMark, Button, Notice, PasswordInput } from "../components/ui";
import { USE_MOCKS } from "../lib/api/client";
import { useAuth } from "../lib/auth";
import { PERSONAS } from "../mocks/world";

const ROLE_TEXT = { user: "Student", professor: "Professor", department_admin: "Department", platform_admin: "Platform" } as const;

const POINTS = [
  "Keys and GPU pods for every team, in one place",
  "Hard limits checked every 5 minutes",
  "An agent proposes; a person always decides",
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

export function SignIn() {
  const { signIn, signInAs, error } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);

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
              {error && <Notice kind="error">{error}</Notice>}
              <div className="field">
                <label htmlFor="email">Email</label>
                <input id="email" className="input" type="email" autoComplete="email" required placeholder="you@aub.edu.lb"
                  value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="password">Password</label>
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
        </div>
      </section>
    </main>
  );
}