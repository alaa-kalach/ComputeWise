// Who is signed in, and which view they are looking at.
//
// Real mode: Supabase email + password login, then GET /me. A login with no ComputeWise
// account gets 403 from /me (sign-up is off, D10) and is signed out with that message.
// Mock mode: pick a seed person; no password, no backend.
//
// `role` comes from /me; a person with several roles (D21) switches view with setView, and
// the choice is remembered in this browser.
//
// Arriving from an invite or password-reset email (authLink.ts), the person is signed in by
// the link but has no password yet (or forgot it): `passwordSetup` says so, and the app shows
// the set-password screen until setNewPassword succeeds.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, USE_MOCKS, setTokenGetter } from "./api/client";
import { getMe } from "./api/endpoints";
import type { Me, Role } from "./api/types";
import { clearLinkFromAddress, readAuthLink, type LinkKind } from "./authLink";
import { supabase } from "./supabase";

interface AuthState {
  me: Me | null;
  loading: boolean;
  error: string | null;
  view: Role | null;
  setView: (role: Role) => void;
  signIn: (email: string, password: string) => Promise<void>;
  signInAs: (personaKey: string) => Promise<void>; // mock mode only
  /** `reason`: shown on the sign-in page afterwards (e.g. the automatic sign-out). */
  signOut: (reason?: string) => Promise<void>;
  notice: string | null; // why the last sign-out happened, for the sign-in page
  passwordSetup: LinkKind | null; // came from an invite or reset link: must choose a password
  setNewPassword: (password: string) => Promise<string | null>; // an error message, or null
  sendPasswordReset: (email: string) => Promise<string | null>; // an error message, or null
}

const AuthContext = createContext<AuthState | null>(null);
// Same lifetime as the login (see supabase.ts): the next person does not inherit your view.
const VIEW_KEY = "computewise.view";

function storedView(): Role | null {
  try {
    return (sessionStorage.getItem(VIEW_KEY) as Role | null) ?? null;
  } catch {
    return null;
  }
}

function rememberView(role: Role | null): void {
  try {
    if (role) sessionStorage.setItem(VIEW_KEY, role);
    else sessionStorage.removeItem(VIEW_KEY);
  } catch {
    /* storage blocked: the view just isn't remembered */
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [view, setViewState] = useState<Role | null>(null);
  // Read before the Supabase client exists (it is created in the effect below), because the
  // client clears the address once it has read the link.
  const [link] = useState(() => (USE_MOCKS ? { kind: null, error: null } : readAuthLink()));
  const [passwordSetup, setPasswordSetup] = useState<LinkKind | null>(link.kind);

  const loadMe = useCallback(async () => {
    try {
      const m = await getMe();
      setMe(m);
      const saved = storedView();
      setViewState(saved && m.roles.includes(saved) ? saved : m.role);
      setError(null);
    } catch (e) {
      setMe(null);
      setPasswordSetup(null);
      setError(e instanceof ApiError && e.status === 403 ? e.message : "Couldn't load your account. Try again.");
      if (!USE_MOCKS) await supabase().auth.signOut();
    }
  }, []);

  useEffect(() => {
    if (USE_MOCKS) {
      setLoading(false);
      return;
    }
    const sb = supabase();
    setTokenGetter(async () => (await sb.auth.getSession()).data.session?.access_token ?? null);
    let active = true;
    if (link.error) {
      setError(link.error);
      clearLinkFromAddress();
    }
    sb.auth.getSession().then(async ({ data }) => {
      if (data.session) await loadMe();
      else setPasswordSetup(null); // the link didn't sign anyone in: plain sign-in page
      if (active) setLoading(false);
    });
    const { data: sub } = sb.auth.onAuthStateChange((event) => {
      if (event === "PASSWORD_RECOVERY") setPasswordSetup("recovery");
      if (event !== "SIGNED_OUT") return;
      // Supabase tells EVERY tab of this site when any tab signs out, but each tab keeps its
      // own login (sessionStorage, see supabase.ts). So a sign-out in Omar's tab must not
      // close Dana's: leave only if THIS tab's login is gone (our own sign-out, or an expired
      // session). setTimeout: Supabase calls must not run inside its own callback (deadlock).
      setTimeout(async () => {
        const { data } = await sb.auth.getSession();
        if (active && !data.session) {
          setMe(null);
          setPasswordSetup(null);
        }
      }, 0);
    });
    return () => {
      active = false;
      sub.subscription.unsubscribe();
    };
  }, [loadMe, link]);

  const signIn = useCallback(
    async (email: string, password: string) => {
      setError(null);
      setNotice(null);
      const { error: err } = await supabase().auth.signInWithPassword({ email, password });
      if (err) {
        setError(err.message === "Invalid login credentials" ? "Wrong email or password." : err.message);
        return;
      }
      setPasswordSetup(null); // signed in with a password: nothing to set
      await loadMe();
    },
    [loadMe],
  );

  const signInAs = useCallback(
    async (personaKey: string) => {
      const { setMockPersona } = await import("../mocks");
      setNotice(null);
      setMockPersona(personaKey);
      rememberView(null);
      await loadMe();
    },
    [loadMe],
  );

  const signOut = useCallback(async (reason?: string) => {
    if (USE_MOCKS) {
      const { setMockPersona } = await import("../mocks");
      setMockPersona(null);
    } else {
      await supabase().auth.signOut();
    }
    rememberView(null);
    setMe(null);
    setViewState(null);
    setPasswordSetup(null);
    setNotice(reason ?? null);
  }, []);

  // "Forgot password?": Supabase emails a one-time link back to this site; it lands on the
  // set-password screen as a "recovery" link (authLink.ts). Supabase answers the same whether
  // or not the email has an account, so the page never reveals who is registered.
  const sendPasswordReset = useCallback(async (email: string) => {
    const { error: err } = await supabase().auth.resetPasswordForEmail(email, { redirectTo: window.location.origin });
    if (!err) return null;
    return err.status === 429 || /rate limit|security purposes/i.test(err.message)
      ? "Too many emails were asked for just now. Wait a minute and try again."
      : "Couldn't send the email. Try again in a minute.";
  }, []);

  const setNewPassword = useCallback(async (password: string) => {
    const { error: err } = await supabase().auth.updateUser({ password });
    if (err) return err.message;
    setPasswordSetup(null);
    return null;
  }, []);

  const setView = useCallback((role: Role) => {
    rememberView(role);
    setViewState(role);
  }, []);

  const value = useMemo(
    () => ({ me, loading, error, notice, view, setView, signIn, signInAs, signOut, passwordSetup, setNewPassword, sendPasswordReset }),
    [me, loading, error, notice, view, setView, signIn, signInAs, signOut, passwordSetup, setNewPassword, sendPasswordReset],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
