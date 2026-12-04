// Task 10: the page the unsubscribe link in a weekly email opens. No login needed.
// Opening it changes nothing (mail scanners open every link in an email); the button does.
// The link's signature is checked by the server, so it can only stop its own reader's email.

import { useState } from "react";

import { BrandMark, Button, Notice } from "../components/ui";
import { unsubscribe } from "../lib/api/endpoints";
import { SignInHero } from "./SignIn";

const WHAT: Record<string, string> = {
  weekly_professor: "the weekly report on your teams",
  weekly_department: "the department's weekly report",
};

export function Unsubscribe() {
  const params = new URLSearchParams(window.location.search);
  const [u, k, s] = [params.get("u") ?? "", params.get("k") ?? "", params.get("s") ?? ""];
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null); // whose email was stopped
  const [error, setError] = useState<string | null>(u && k && s ? null : "This unsubscribe link is not complete.");

  const stop = async () => {
    setBusy(true);
    setError(null);
    try {
      setDone((await unsubscribe(u, k, s)).name);
    } catch (e) {
      setError(e instanceof Error ? e.message : "That didn't work. Try again later.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="signin">
      <SignInHero />
      <section className="signin-side">
        <div className="signin-card">
          <div className="signin-title">
            <BrandMark />
            <div>
              <h2>{done ? "Unsubscribed" : "Unsubscribe"}</h2>
              <p className="signin-sub">{WHAT[k] ?? "a ComputeWise email"}</p>
            </div>
          </div>
          {error && <Notice kind="error">{error}</Notice>}
          {done ? (
            <p>
              Done: {done} won't get {WHAT[k] ?? "this email"} anymore. You can turn it back on from your dashboard,
              under Last week's report. Invites and password emails still come.
            </p>
          ) : (
            !error?.includes("not complete") && (
              <>
                <p>Stop getting {WHAT[k] ?? "this email"} every Monday? You can turn it back on from your dashboard.</p>
                <Button variant="primary" busy={busy} onClick={stop}>
                  Stop this email
                </Button>
              </>
            )
          )}
          <p className="item-meta">
            <a href="/">Go to ComputeWise</a>
          </p>
        </div>
      </section>
    </main>
  );
}
