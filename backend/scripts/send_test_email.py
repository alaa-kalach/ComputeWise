"""Send one test email to check the email settings (task 11). Run on your machine or the server.

From backend/:
    python -m scripts.send_test_email you@example.edu

Uses SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, EMAIL_FROM and EMAIL_FROM_NAME from .env,
the same settings the weekly emails use. The attempt is recorded in email_log (kind "test"),
like every email the app sends. Prints the settings it used (never the password) and what went
wrong if the send failed.
"""

import argparse
import sys
from datetime import datetime, timezone

from sqlmodel import Session

from app.core.config import get_settings
from app.core.db import get_engine
from app.email.log import send_and_log

HINTS = {
    "not set up": "Fill in SMTP_HOST and EMAIL_FROM in .env.",
    "login refused": "SMTP_USER or SMTP_PASSWORD is wrong. For Brevo: the SMTP login (…@smtp-brevo.com) and an SMTP key, not your account password.",
    "recipient refused": "The provider refused that address.",
    "could not reach": "Check SMTP_HOST and SMTP_PORT (587, or 465 for SSL), and that this network allows outgoing SMTP.",
    "server answered 5": "The provider refused the email. For Brevo: is EMAIL_FROM a verified sender, and is the account activated for sending?",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Send one ComputeWise test email.")
    parser.add_argument("to", help="where to send it")
    args = parser.parse_args()
    if "@" not in args.to:
        print("Not an email address.", file=sys.stderr)
        return 2

    s = get_settings()
    print(f"Server: {s.smtp_host or '(not set)'}:{s.smtp_port}   login: {s.smtp_user or '(none)'}")
    print(f"From:   {s.email_from_name} <{s.email_from or '(not set)'}>")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with Session(get_engine()) as session:
        row = send_and_log(
            session,
            kind="test",
            to=args.to,
            subject="ComputeWise test email",
            text=f"This is a test email from ComputeWise, sent {now}.\n\nIf you can read it, the email settings work.",
            html=f"<p>This is a test email from ComputeWise, sent {now}.</p><p>If you can read it, the email settings work.</p>",
        )
        status, attempts, error = row.status, row.attempts, row.error  # read before commit expires the row
        session.commit()

    if status == "sent":
        print(f"Sent to {args.to} ({attempts} attempt{'s' if attempts != 1 else ''}). Check the inbox and the spam folder.")
        return 0
    print(f"Not sent after {attempts} attempt(s): {error}", file=sys.stderr)
    hint = next((h for key, h in HINTS.items() if key in (error or "")), None)
    if hint:
        print(hint, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
