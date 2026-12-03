"""send_and_log(): send one email and record the attempt in email_log (task 11).

Like write_audit, it adds the row to the session and the caller commits. A job sending many
emails commits after each one, so a crash halfway keeps the rows of the emails already sent.
"""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session

from app.email.sender import send_email
from app.models import EmailLog

log = logging.getLogger(__name__)


def send_and_log(
    session: Session,
    *,
    kind: str,
    to: str,
    subject: str,
    text: str,
    html: str | None = None,
    user_id: uuid.UUID | None = None,
) -> EmailLog:
    """Send, then add an email_log row saying how it went. Never raises on a failed send."""
    result = send_email(to, subject, text, html)
    row = EmailLog(
        kind=kind,
        to_email=to,
        user_id=user_id,
        subject=subject[:300],
        status="sent" if result.ok else "failed",
        attempts=result.attempts,
        error=(result.error or "")[:300] or None,
    )
    session.add(row)
    session.flush()
    if not result.ok:
        log.warning("Email %s to user %s failed after %d attempt(s): %s",
                    kind, user_id or "-", result.attempts, result.error)
    return row
