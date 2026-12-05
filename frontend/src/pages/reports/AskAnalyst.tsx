import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";

import { Button } from "../../components/ui";
import { USE_MOCKS } from "../../lib/api/client";
import { askAnalyst } from "../../lib/api/endpoints";

type Message = { role: "user" | "assistant"; text: string; tools?: string[]; failed?: boolean };

const MAX = 500;
const HISTORY = 6; // earlier messages sent with each question, so follow-ups make sense
export type AnalystRole = "professor" | "department";

/** Example questions per dashboard. They never name a team: every account sees its own data. */
export const EXAMPLES: Record<AnalystRole, string[]> = {
  professor: [
    "Who stopped pods in my teams this month, and why?",
    "Which of my teams is running low, and why?",
    "What top-ups did I make last month, and why?",
  ],
  department: [
    "How much has each professor spent this month?",
    "Which professors are close to their budget ceiling?",
    "Which provider accounts pay for the most spend this month?",
  ],
};

const WORDS: Record<AnalystRole, { records: string; ask: string }> = {
  professor: {
    records: "Answers from your teams' records. It only reads.",
    ask: "Ask anything about your teams' budgets and spend.",
  },
  department: {
    records: "Answers from the department's records. It only reads.",
    ask: "Ask anything about the professors' budgets and spend and the provider accounts.",
  },
};

const ASK_EVENT = "computewise:ask";
const ASK_KEY = "computewise.ask"; // a question from an email link, kept until the chat is on screen

/** Open the chat and ask this question (the questions under the weekly summary). With no
 *  question, just open it, ready for the person to type his own. */
export function askTheAnalyst(question = ""): void {
  window.dispatchEvent(new CustomEvent<string>(ASK_EVENT, { detail: question }));
}

/** A weekly email links to `<app>/?ask=<question>`. Called once as the app opens: keeps the
 *  question for this browser session (the person may have to sign in first), and takes it out of
 *  the address so a refresh doesn't ask again. The chat asks it when it appears. */
export function keepAskFromAddress(): void {
  const params = new URLSearchParams(window.location.search);
  const question = params.get("ask")?.trim();
  if (!question) return;
  try {
    sessionStorage.setItem(ASK_KEY, question.slice(0, MAX));
  } catch {
    /* storage blocked: the link just opens the dashboard */
  }
  params.delete("ask");
  const rest = params.toString();
  window.history.replaceState(window.history.state, "", window.location.pathname + (rest ? `?${rest}` : "") + window.location.hash);
}

function takeKeptQuestion(): string | null {
  try {
    const q = sessionStorage.getItem(ASK_KEY);
    if (q) sessionStorage.removeItem(ASK_KEY);
    return q;
  } catch {
    return null;
  }
}

/** Ask the analyst: a chat that floats over the professor and department dashboards. A button
 *  stays in the bottom-right corner while you scroll; it opens the chat. The analyst only
 *  reads. The chat lives in this page only: a refresh starts it empty. */
export function AskAnalyst({ role }: { role: AnalystRole }) {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages, busy, open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const send = async (text: string) => {
    const question = text.trim();
    if (!question || busy) return;
    const history = messages
      .filter((m) => !m.failed)
      .slice(-HISTORY)
      .map((m) => ({ role: m.role, content: m.text.slice(0, 2000) }));
    setMessages((ms) => [...ms, { role: "user", text: question }]);
    setDraft("");
    setBusy(true);
    try {
      const a = await askAnalyst(question, history);
      setMessages((ms) => [...ms, { role: "assistant", text: a.answer, tools: a.tools_used }]);
    } catch (err) {
      const why = err instanceof Error ? err.message : "The analyst couldn't answer";
      setMessages((ms) => [...ms, { role: "assistant", text: why, failed: true }]);
    } finally {
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  // Questions from outside the chat: a button under the weekly summary, or an email link.
  const sendRef = useRef(send);
  sendRef.current = send;
  useEffect(() => {
    const ask = (question: string) => {
      setOpen(true);
      if (question.trim()) void sendRef.current(question);
      else inputRef.current?.focus(); // open, empty: the cursor waits in the box
    };
    const onAsk = (e: Event) => ask((e as CustomEvent<string>).detail);
    window.addEventListener(ASK_EVENT, onAsk);
    const kept = takeKeptQuestion();
    if (kept) ask(kept);
    return () => window.removeEventListener(ASK_EVENT, onAsk);
  }, []);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void send(draft);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void send(draft);
    }
  };

  const raised = USE_MOCKS ? " analyst-raised" : ""; // above the mock tools in mock mode

  return (
    <>
      {open && (
        <div id="analyst-chat" className={`analyst-panel${raised}`} role="dialog" aria-label="Ask the analyst">
          <div className="analyst-head">
            <div>
              <h2>Ask the analyst</h2>
              <span className="muted">{WORDS[role].records}</span>
            </div>
            <div className="analyst-head-actions">
              {messages.length > 0 && (
                <Button size="sm" variant="quiet" onClick={() => setMessages([])} disabled={busy}>Clear</Button>
              )}
              <Button size="sm" variant="quiet" aria-label="Close the chat" onClick={() => setOpen(false)}>✕</Button>
            </div>
          </div>

          <div className="analyst-list" ref={listRef} aria-live="polite">
            {messages.length === 0 && (
              <div className="analyst-empty">
                <p>{WORDS[role].ask} For example:</p>
                {EXAMPLES[role].map((x) => (
                  <button key={x} type="button" className="analyst-example" onClick={() => void send(x)}>{x}</button>
                ))}
              </div>
            )}
            {messages.map((m, i) => (
              <div key={i} className={`analyst-msg ${m.role}${m.failed ? " failed" : ""}`}>
                {m.role === "assistant" && !m.failed ? <Formatted text={m.text} /> : <p>{m.text}</p>}
                {m.tools && m.tools.length > 0 && (
                  <span className="analyst-tools">Looked at: {m.tools.map((t) => t.replace(/_/g, " ")).join(", ")}</span>
                )}
              </div>
            ))}
            {busy && <div className="analyst-msg assistant thinking">Thinking…</div>}
          </div>

          <form className="analyst-form" onSubmit={onSubmit}>
            <label htmlFor="analyst-input" className="sr-only">Your question</label>
            <textarea id="analyst-input" ref={inputRef} className="textarea" rows={2} maxLength={MAX}
              value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKeyDown}
              placeholder="Ask a question… (Enter to send)" />
            <Button type="submit" variant="primary" busy={busy} disabled={!draft.trim()}>Send</Button>
          </form>
        </div>
      )}

      <button type="button" className={`analyst-fab${raised}`} aria-expanded={open} aria-controls="analyst-chat"
        onClick={() => setOpen((o) => !o)}>
        <span className="analyst-bubble" aria-hidden="true">
          <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
            strokeLinecap="round" strokeLinejoin="round">
            <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z" />
            <path d="M8.5 10.5h7M8.5 13.5h4" />
          </svg>
        </span>
        <span className="analyst-label">Ask analyst</span>
      </button>
    </>
  );
}
/** The model writes a little Markdown: **bold**, "- " lists and "1. " lists. Show those, as
 *  React elements (never as raw HTML), and leave any other text exactly as written. */
export function Formatted({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  // `start`: the number the model wrote on a numbered list's first item. A "- " list between
  // "1." and "2." ends the numbered list, so the next one must start at 2, not again at 1.
  let list: { ordered: boolean; start: number; items: string[] } | null = null;
  const flush = () => {
    if (!list) return;
    const items = list.items.map((it, i) => <li key={i}>{inline(it)}</li>);
    blocks.push(list.ordered
      ? <ol key={blocks.length} start={list.start}>{items}</ol>
      : <ul key={blocks.length}>{items}</ul>);
    list = null;
  };
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const bullet = /^[-*•]\s+(.*)$/.exec(line);
    const numbered = /^(\d+)[.)]\s+(.*)$/.exec(line);
    if (bullet || numbered) {
      const ordered = !!numbered;
      if (list && list.ordered !== ordered) flush();
      list ??= { ordered, start: numbered ? Number(numbered[1]) : 1, items: [] };
      list.items.push(bullet ? bullet[1] : numbered![2]);
      continue;
    }
    flush();
    if (line) blocks.push(<p key={blocks.length}>{inline(line.replace(/^#{1,6}\s+/, ""))}</p>);
  }
  flush();
  return <div className="analyst-text">{blocks}</div>;
}

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4
      ? <strong key={i}>{part.slice(2, -2)}</strong>
      : <span key={i}>{part}</span>);
}