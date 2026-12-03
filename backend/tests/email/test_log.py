"""send_and_log (task 11): every send leaves one email_log row, sent or failed.
The SMTP send itself is replaced; test_sender.py covers it."""

from sqlmodel import Session, select

from app.email import log as log_mod
from app.email.log import send_and_log
from app.email.sender import SendResult
from app.models import EmailLog, User


def fake_send(result: SendResult, calls: list):
    def send(to, subject, text, html=None):
        calls.append((to, subject, text, html))
        return result
    return send


def test_a_sent_email_is_logged(session: Session, monkeypatch):
    calls: list = []
    monkeypatch.setattr(log_mod, "send_email", fake_send(SendResult(ok=True, attempts=1), calls))
    karim = session.exec(select(User)).first()
    row = send_and_log(session, kind="weekly_professor", to=karim.email, subject="Your week",
                       text="t", html="<p>h</p>", user_id=karim.id)
    assert calls == [(karim.email, "Your week", "t", "<p>h</p>")]
    saved = session.get(EmailLog, row.id)
    assert (saved.kind, saved.to_email, saved.user_id, saved.status, saved.attempts, saved.error) == \
        ("weekly_professor", karim.email, karim.id, "sent", 1, None)
    assert saved.created_at is not None


def test_a_failed_email_is_logged_with_its_error(session: Session, monkeypatch):
    monkeypatch.setattr(log_mod, "send_email",
                        fake_send(SendResult(ok=False, attempts=3, error="the mail server closed the connection"), []))
    row = send_and_log(session, kind="test", to="nobody@ex.edu", subject="Test", text="t")
    saved = session.get(EmailLog, row.id)
    assert (saved.status, saved.attempts, saved.error, saved.user_id) == \
        ("failed", 3, "the mail server closed the connection", None)


def test_not_set_up_is_logged_as_failed_with_no_attempt(session: Session, monkeypatch):
    monkeypatch.setattr(log_mod, "send_email",
                        fake_send(SendResult(ok=False, attempts=0, error="email is not set up (SMTP_HOST / EMAIL_FROM)"), []))
    row = send_and_log(session, kind="test", to="a@ex.edu", subject="Test", text="t")
    assert (row.status, row.attempts) == ("failed", 0) and "not set up" in row.error
