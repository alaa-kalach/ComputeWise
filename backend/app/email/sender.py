"""send_email(): one email through the provider's SMTP server, with retries (task 11).

Plain SMTP works with any provider (Brevo, Gmail, Resend, SendGrid...), and Supabase's own
sign-in emails can use the same account (Authentication > Emails > SMTP settings, task 33),
so there is one sender for everything.

Settings (.env / Vercel): SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, EMAIL_FROM,
EMAIL_FROM_NAME. Port 465 uses SSL from the start; any other port (587) upgrades with STARTTLS.
Without SMTP_HOST or EMAIL_FROM, nothing is sent and the result says why.

Retries: a send that fails for a reason that can pass (the server is unreachable, drops the
connection, or answers 4xx "try later") is tried again, up to MAX_ATTEMPTS in all, waiting
a little longer each time. A refusal that will not pass (wrong password, bad address, 5xx) is
not retried. send_email never raises: the caller gets a SendResult and decides what to log.
"""

from __future__ import annotations

import logging
import smtplib
import socket
import ssl
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from app.core.config import get_settings

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
BACKOFF_SECONDS = (2, 5)  # wait before the 2nd and the 3rd attempt
TIMEOUT_SECONDS = 15


@dataclass(frozen=True)
class SendResult:
    ok: bool
    attempts: int
    error: str | None = None  # short and safe to store: never the password


class _Permanent(Exception):
    """A refusal that another try will not fix."""


def is_configured() -> bool:
    s = get_settings()
    return bool(s.smtp_host and s.email_from)


def build_message(to: str, subject: str, text: str, html: str | None = None) -> EmailMessage:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = formataddr((s.email_from_name, s.email_from)) if s.email_from_name else s.email_from
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=s.email_from.rsplit("@", 1)[-1] or None)
    msg.set_content(text)  # plain text for every mail reader
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def _send_once(msg: EmailMessage) -> None:
    s = get_settings()
    context = ssl.create_default_context()
    if s.smtp_port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=TIMEOUT_SECONDS, context=context)
    else:
        server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=TIMEOUT_SECONDS)
    with server:
        if s.smtp_port != 465:
            server.starttls(context=context)
        if s.smtp_user:
            server.login(s.smtp_user, s.smtp_password)
        server.send_message(msg)


def _classify(exc: Exception) -> tuple[bool, str]:
    """(can another try help?, a short error to store)."""
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False, f"login refused ({exc.smtp_code})"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _ in exc.recipients.values()]
        return all(400 <= c < 500 for c in codes), f"recipient refused ({', '.join(map(str, codes))})"
    if isinstance(exc, smtplib.SMTPResponseException):
        return 400 <= exc.smtp_code < 500, f"server answered {exc.smtp_code}"
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return True, "the mail server closed the connection"
    if isinstance(exc, smtplib.SMTPException):  # e.g. STARTTLS not offered: a setup problem
        return False, f"mail server problem ({type(exc).__name__})"
    if isinstance(exc, (socket.timeout, TimeoutError, ConnectionError, OSError)):
        # SMTPException is an OSError too, so this comes after it
        return True, f"could not reach the mail server ({type(exc).__name__})"
    return False, f"unexpected error ({type(exc).__name__})"


def send_email(to: str, subject: str, text: str, html: str | None = None) -> SendResult:
    """Send one email. Never raises."""
    if not is_configured():
        return SendResult(ok=False, attempts=0, error="email is not set up (SMTP_HOST / EMAIL_FROM)")
    msg = build_message(to, subject, text, html)
    error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            _send_once(msg)
            return SendResult(ok=True, attempts=attempt)
        except Exception as exc:  # noqa: BLE001 - every failure becomes a SendResult
            retry, error = _classify(exc)
            log.warning("Email send attempt %d of %d failed: %s", attempt, MAX_ATTEMPTS, error)
            if not retry or attempt == MAX_ATTEMPTS:
                return SendResult(ok=False, attempts=attempt, error=error)
            time.sleep(BACKOFF_SECONDS[attempt - 1])
    return SendResult(ok=False, attempts=MAX_ATTEMPTS, error=error)  # not reached
