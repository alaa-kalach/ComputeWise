import { useState, type FormEvent } from "react";

import { Button, Notice } from "../../components/ui";
import { askAnalyst } from "../../lib/api/endpoints";
import type { AnalystAnswer } from "../../lib/api/types";

const MAX = 500;
const EXAMPLES = [
  "Why did FYP Team 1 spend so much this week?",
  "Who stopped pods in my teams this month, and why?",
  "Will any of my teams run out before the end of the month?",
];

/** Ask the analyst: a read-only question about spend, answered from the ledger and audit log.
 *  On the professor and department dashboards. It can only read; it never changes anything. */
export function AskAnalyst() {
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState("");
  const [answer, setAnswer] = useState<AnalystAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    setError(null);
    setAnswer(null);
    setAsked(q);
    try {
      setAnswer(await askAnalyst(q));
    } catch (err) {
      setError(err instanceof Error ? err.message : "The analyst couldn't answer");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="group" aria-labelledby="h-ask">
      <div className="group-head">
        <div className="group-title">
          <h2 id="h-ask">Ask the analyst</h2>
          <span className="muted">Questions about your teams' spend, answered from the records. It only reads.</span>
        </div>
      </div>

      <form onSubmit={submit}>
        <div className="field">
          <label htmlFor="ask-question">Your question</label>
          <textarea id="ask-question" className="textarea" maxLength={MAX} rows={2} value={question}
            onChange={(e) => setQuestion(e.target.value)} placeholder={EXAMPLES[0]} />
          <span className="hint">
            For example: {EXAMPLES.slice(1).map((x) => `“${x}”`).join(" or ")}
          </span>
        </div>
        <Button type="submit" variant="primary" busy={busy} disabled={!question.trim()}>
          {busy ? "Thinking…" : "Ask"}
        </Button>
      </form>

      {error && <Notice kind="error">{error}</Notice>}
      {answer && (
        <div className="panel" aria-live="polite" style={{ marginTop: 12 }}>
          <p className="muted" style={{ marginTop: 0 }}>{asked}</p>
          <p style={{ whiteSpace: "pre-wrap" }}>{answer.answer}</p>
          {answer.tools_used.length > 0 && (
            <p className="hint">Looked at: {answer.tools_used.map((t) => t.replace(/_/g, " ")).join(", ")}</p>
          )}
        </div>
      )}
    </section>
  );
}