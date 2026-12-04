"""Send a Supabase invite email to someone a professor just added (A5).

Public sign-up is off (D10), so a new student has no Supabase account yet. The invite
creates one and emails a link to set a password; on first login, app.core.auth links it to
the users row by email.

Needs SUPABASE_SERVICE_ROLE_KEY (server-side only, never in the frontend). Without it, or
if Supabase can't be reached, nothing is sent and the caller reports invited=false; the
person can then be invited from the Supabase dashboard (Authentication > Users > Invite).

Either kind of Supabase server key works there:
  - the legacy service_role key (a JWT, "eyJ..."): sent as apikey AND as the Bearer token;
  - a new secret key ("sb_secret_..."): sent as apikey ONLY. It is not a JWT, so Supabase
    rejects it in the Authorization header (401). The legacy keys are being retired, so the
    next key made in the dashboard is likely this kind.

The email's link lands on APP_URL when it is set (sent as redirect_to; Supabase only accepts it
if it is in Authentication > URL Configuration > Redirect URLs), otherwise on the Site URL.
"""

import logging

import httpx

from app.core.config import get_settings

log = logging.getLogger(__name__)


def auth_headers(key: str) -> dict[str, str]:
    """Headers for a Supabase admin call with a server key (see the module docstring)."""
    if key.startswith("sb_secret_"):
        return {"apikey": key}
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def send_invite(email: str) -> bool:
    """True if Supabase accepted the invite. Never raises."""
    settings = get_settings()
    key = settings.supabase_service_role_key.strip()  # a pasted key often brings a space along
    if not key or not settings.supabase_url:
        return False
    params = {"redirect_to": settings.app_url} if settings.app_url else {}
    try:
        resp = httpx.post(
            f"{settings.supabase_url}/auth/v1/invite",
            headers=auth_headers(key),
            params=params,
            json={"email": email},
            timeout=15,
        )
    except httpx.HTTPError as exc:
        log.warning("Supabase invite failed for a new member: %s", type(exc).__name__)
        return False
    if resp.status_code >= 400:
        # 422 "already registered" also lands here: the account exists, so login works anyway.
        log.warning("Supabase invite returned %s", resp.status_code)
        return False
    return True


def send_sign_in_link(email: str) -> bool:
    """Email a fresh "set your password" link to someone who already has a Supabase account but
    never signed in (his invite expired or got lost). Supabase refuses a second invite to the same
    address (422), so this uses the password-recovery email instead: it works the same for him,
    and following it confirms his account. True if Supabase accepted it. Never raises."""
    settings = get_settings()
    key = settings.supabase_service_role_key.strip()
    if not key or not settings.supabase_url:
        return False
    params = {"redirect_to": settings.app_url} if settings.app_url else {}
    try:
        resp = httpx.post(
            f"{settings.supabase_url}/auth/v1/recover",
            headers=auth_headers(key),
            params=params,
            json={"email": email},
            timeout=15,
        )
    except httpx.HTTPError as exc:
        log.warning("Supabase sign-in link failed: %s", type(exc).__name__)
        return False
    if resp.status_code >= 400:
        log.warning("Supabase recover returned %s", resp.status_code)
        return False
    return True
