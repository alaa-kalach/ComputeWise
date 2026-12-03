"""send_email (task 11): what is sent, and which failures are retried. No network: the SMTP
classes are replaced by a fake server that records what it was asked to do."""

import smtplib
from types import SimpleNamespace

import pytest

from app.email import sender
from app.email.sender import MAX_ATTEMPTS, send_email

SETTINGS = dict(smtp_host="smtp.example.com", smtp_port=587, smtp_user="apikey", smtp_password="s3cret",
                email_from="reports@computewise.example.edu", email_from_name="ComputeWise")


class FakeServer:
    """Stands in for smtplib.SMTP / SMTP_SSL. `failures` are raised by send_message, one per call."""

    failures: list[Exception] = []
    log: list[tuple] = []

    def __init__(self, host, port, timeout=None, context=None):
        FakeServer.log.append(("connect", type(self).__name__, host, port))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeServer.log.append(("starttls",))

    def login(self, user, password):
        FakeServer.log.append(("login", user, password))

    def send_message(self, msg):
        if FakeServer.failures:
            raise FakeServer.failures.pop(0)
        FakeServer.log.append(("sent", msg))


class FakeSSL(FakeServer):
    pass


@pytest.fixture
def smtp(monkeypatch):
    FakeServer.failures = []
    FakeServer.log = []
    monkeypatch.setattr(sender.smtplib, "SMTP", FakeServer)
    monkeypatch.setattr(sender.smtplib, "SMTP_SSL", FakeSSL)
    monkeypatch.setattr(sender.time, "sleep", lambda s: FakeServer.log.append(("sleep", s)))
    return FakeServer


def use(monkeypatch, **overrides):
    settings = SimpleNamespace(**{**SETTINGS, **overrides})
    monkeypatch.setattr(sender, "get_settings", lambda: settings)


def sent(smtp):
    return [entry[1] for entry in smtp.log if entry[0] == "sent"]


def test_sends_text_and_html_from_the_named_sender(monkeypatch, smtp):
    use(monkeypatch)
    result = send_email("karim@ex.edu", "Your week", "Plain text", "<p>HTML</p>")
    assert result.ok and result.attempts == 1 and result.error is None
    (msg,) = sent(smtp)
    assert msg["To"] == "karim@ex.edu" and msg["Subject"] == "Your week"
    assert msg["From"] == "ComputeWise <reports@computewise.example.edu>"
    assert msg.get_body(("plain",)).get_content().strip() == "Plain text"
    assert msg.get_body(("html",)).get_content().strip() == "<p>HTML</p>"
    assert ("starttls",) in smtp.log and ("login", "apikey", "s3cret") in smtp.log


def test_port_465_uses_ssl_and_no_starttls(monkeypatch, smtp):
    use(monkeypatch, smtp_port=465)
    assert send_email("karim@ex.edu", "s", "t").ok
    assert smtp.log[0] == ("connect", "FakeSSL", "smtp.example.com", 465)
    assert ("starttls",) not in smtp.log


@pytest.mark.parametrize("missing", ["smtp_host", "email_from"])
def test_nothing_is_sent_when_not_set_up(monkeypatch, smtp, missing):
    use(monkeypatch, **{missing: ""})
    result = send_email("karim@ex.edu", "s", "t")
    assert not result.ok and result.attempts == 0 and "not set up" in result.error
    assert smtp.log == []


@pytest.mark.parametrize("failure", [
    smtplib.SMTPServerDisconnected("dropped"),
    ConnectionRefusedError(),
    TimeoutError(),
    smtplib.SMTPResponseException(421, b"try later"),
])
def test_a_passing_failure_is_retried_then_sent(monkeypatch, smtp, failure):
    use(monkeypatch)
    smtp.failures = [failure]
    result = send_email("karim@ex.edu", "s", "t")
    assert result.ok and result.attempts == 2
    assert ("sleep", 2) in smtp.log and len(sent(smtp)) == 1


def test_gives_up_after_the_last_attempt(monkeypatch, smtp):
    use(monkeypatch)
    smtp.failures = [smtplib.SMTPServerDisconnected("dropped")] * MAX_ATTEMPTS
    result = send_email("karim@ex.edu", "s", "t")
    assert not result.ok and result.attempts == MAX_ATTEMPTS
    assert result.error == "the mail server closed the connection"
    assert [e for e in smtp.log if e[0] == "sleep"] == [("sleep", 2), ("sleep", 5)]


@pytest.mark.parametrize("failure, error", [
    (smtplib.SMTPAuthenticationError(535, b"bad credentials"), "login refused (535)"),
    (smtplib.SMTPRecipientsRefused({"x@ex.edu": (550, b"no such user")}), "recipient refused (550)"),
    (smtplib.SMTPResponseException(554, b"rejected"), "server answered 554"),
    (smtplib.SMTPNotSupportedError("no STARTTLS"), "mail server problem (SMTPNotSupportedError)"),
])
def test_a_permanent_refusal_is_not_retried(monkeypatch, smtp, failure, error):
    use(monkeypatch)
    smtp.failures = [failure]
    result = send_email("karim@ex.edu", "s", "t")
    assert not result.ok and result.attempts == 1 and result.error == error
    assert not [e for e in smtp.log if e[0] == "sleep"]


def test_the_password_never_reaches_the_error(monkeypatch, smtp):
    use(monkeypatch)
    smtp.failures = [smtplib.SMTPAuthenticationError(535, b"s3cret is wrong")]
    assert "s3cret" not in send_email("karim@ex.edu", "s", "t").error
