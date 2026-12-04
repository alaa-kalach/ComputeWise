"""The unsubscribe link in the weekly emails (task 10).

Each email carries a link for its reader only:

    <APP_URL>/unsubscribe?u=<user id>&k=<weekly_professor|weekly_department>&s=<signature>

The signature is an HMAC of the user id and the kind, keyed from JOB_SECRET (no new setting),
so nobody can unsubscribe someone else by editing the link. The link opens a page with a
button; the button calls POST /email/unsubscribe. Opening the link alone changes nothing,
because mail scanners open every link in an email to check it.

    POST /email/unsubscribe  {"u": "...", "k": "...", "s": "..."}   no login; audited

Without JOB_SECRET or APP_URL there is no link (the dashboard setting still works).
"""
from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session

from app.core.audit import write_audit
from app.core.config import get_settings
from app.core.db import get_session
from app.email.settings import KINDS, set_email
from app.models import User

router = APIRouter(tags=["email"])


def _key() -> bytes | None:
    secret = get_settings().job_secret
    if not secret:
        return None
    # A key of its own, made from JOB_SECRET, so a link's signature tells nothing about the secret.
    return hmac.new(secret.encode(), b"computewise-unsubscribe-v1", hashlib.sha256).digest()


def sign(user_id: uuid.UUID, kind: str) -> str | None:
    key = _key()
    if key is None:
        return None
    return hmac.new(key, f"{user_id}:{kind}".encode(), hashlib.sha256).hexdigest()[:32]


def unsubscribe_link(user_id: uuid.UUID, kind: str) -> str | None:
    """The link for one person and one email, or None when it can't be made."""
    app_url, signature = get_settings().app_url, sign(user_id, kind)
    if not app_url or not signature:
        return None
    return f"{app_url}/unsubscribe?{urlencode({'u': str(user_id), 'k': kind, 's': signature})}"


class UnsubscribeIn(BaseModel):
    u: uuid.UUID
    k: str
    s: str


class UnsubscribeOut(BaseModel):
    kind: str
    name: str  # whose email it was, for the page: "Dana Haddad won't get this email anymore"


@router.post("/email/unsubscribe", response_model=UnsubscribeOut)
def unsubscribe(body: UnsubscribeIn, session: Annotated[Session, Depends(get_session)]) -> UnsubscribeOut:
    expected = sign(body.u, body.k) if body.k in KINDS else None
    if expected is None or not hmac.compare_digest(expected, body.s):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This unsubscribe link is not valid")
    user = session.get(User, body.u)
    if user is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This unsubscribe link is not valid")
    if set_email(session, user.id, body.k, False):
        write_audit(session, user.id, "email_settings.update", "user", user.id,
                    {"changed": {body.k: False}, "from": "email_link"})
    name = user.name
    session.commit()  # twice is fine: the second click changes nothing
    return UnsubscribeOut(kind=body.k, name=name)
