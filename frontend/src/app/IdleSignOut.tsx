import { useEffect, useRef, useState } from "react";

import { Button, Modal } from "../components/ui";
import { useAuth } from "../lib/auth";

/** Minutes without activity before an automatic sign-out: VITE_IDLE_MINUTES, 30 if unset,
 *  0 = never (e.g. for a long demo). */
export function idleMinutes(raw: string | undefined): number {
  if (raw === undefined || raw.trim() === "") return 30;
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? n : 30;
}
export const IDLE_MINUTES = idleMinutes(import.meta.env.VITE_IDLE_MINUTES);
const WARN_MS = 2 * 60_000; // the warning shows this long before the sign-out

// What counts as the person being there. The page's own background refreshes don't, or an
// open tab would never time out.
const ACTIVITY = ["mousedown", "mousemove", "keydown", "touchstart", "wheel", "scroll"] as const;

/** Signs this tab out after `minutes` without activity, with a warning 2 minutes before.
 *  Per tab, like the login itself (each tab keeps its own, see supabase.ts): a tab signed in as
 *  someone else is not touched. An open tab can approve access, issue keys and move budgets,
 *  so it must not stay signed in forever on a shared computer. */
export function IdleSignOut({ minutes = IDLE_MINUTES }: { minutes?: number }) {
  const { signOut } = useAuth();
  const last = useRef(Date.now());
  const [left, setLeft] = useState<number | null>(null); // ms left, while the warning shows

  useEffect(() => {
    if (!minutes) return;
    const limit = minutes * 60_000;
    last.current = Date.now();
    const onActivity = () => {
      last.current = Date.now();
    };
    const check = () => {
      const remaining = limit - (Date.now() - last.current);
      if (remaining <= 0) {
        window.clearInterval(timer); // once: the sign-out takes a moment
        void signOut(`You were signed out after ${minutes} minutes without activity.`);
        return;
      }
      setLeft(remaining <= WARN_MS ? remaining : null);
    };
    for (const e of ACTIVITY) window.addEventListener(e, onActivity, { passive: true, capture: true });
    // Every second, from the clock: a tab in the background has its timers slowed down, so the
    // time is measured, not counted. Coming back to the tab checks at once.
    const timer = window.setInterval(check, 1000);
    document.addEventListener("visibilitychange", check);
    return () => {
      for (const e of ACTIVITY) window.removeEventListener(e, onActivity, { capture: true });
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [minutes, signOut]);

  const stay = () => {
    last.current = Date.now();
    setLeft(null);
  };

  const seconds = left === null ? 0 : Math.ceil(left / 1000);
  return (
    <Modal
      open={left !== null}
      title="Are you still there?"
      onClose={stay}
      footer={
        <>
          <Button onClick={() => void signOut()}>Sign out now</Button>
          <Button variant="primary" onClick={stay}>Stay signed in</Button>
        </>
      }
    >
      <p>
        You'll be signed out in {seconds >= 60 ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}` : `${seconds} seconds`}{" "}
        because nothing has happened on this page for a while.
      </p>
    </Modal>
  );
}
