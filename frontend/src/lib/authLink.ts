// Did this page open from a Supabase email link? An invite ("set your password") or a
// password reset arrives as https://<site>/#access_token=...&type=invite (or type=recovery).
// Supabase reads that address and then clears it, so it is read ONCE, as the page opens,
// before the Supabase client is created (see auth.tsx).

export type LinkKind = "invite" | "recovery";

export interface AuthLink {
  kind: LinkKind | null; // the person must choose a password before anything else
  error: string | null; // the link was expired or already used
}

export function readAuthLink(hash: string = typeof window === "undefined" ? "" : window.location.hash): AuthLink {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const type = params.get("type");
  const kind = params.get("access_token") && (type === "invite" || type === "recovery") ? type : null;
  let error: string | null = null;
  if (params.get("error") || params.get("error_code")) {
    error =
      params.get("error_code") === "otp_expired"
        ? "This link has expired or was already used. Ask for a new one, or use “Forgot password?”."
        : `This link didn't work: ${params.get("error_description") ?? "unknown error"}.`;
  }
  return { kind, error };
}

/** Remove a failed link's error from the address, so a refresh doesn't show it again. */
export function clearLinkFromAddress(): void {
  if (typeof window !== "undefined" && window.location.hash) {
    window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
  }
}
