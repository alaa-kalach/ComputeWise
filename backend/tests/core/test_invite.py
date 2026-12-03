"""send_invite with either kind of Supabase server key.

The legacy service_role key is a JWT ("eyJ...") and goes in apikey AND as the Bearer token.
A new secret key ("sb_secret_...") is not a JWT: Supabase rejects it in the Authorization
header (401), so it goes in apikey only. APP_URL, when set, is sent as redirect_to so the
email links back to the deployed app. No network: httpx.post is replaced.
"""

import logging
from types import SimpleNamespace

import httpx
import pytest

from app.core import invite as invite_mod
from app.core.invite import auth_headers, send_invite

URL = "https://example.supabase.co"
LEGACY = "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.sig"
SECRET = "sb_secret_abc123_def456"


@pytest.fixture
def calls(monkeypatch):
    """Every POST send_invite makes, and the status Supabase answers with (default 200)."""
    made: list[dict] = []
    answer = {"status": 200}

    def fake_post(url, headers, json, timeout, params=None):
        made.append({"url": url, "headers": headers, "json": json, "params": params or {}})
        return SimpleNamespace(status_code=answer["status"])

    monkeypatch.setattr(invite_mod.httpx, "post", fake_post)
    return SimpleNamespace(made=made, answer=answer)


def use_key(monkeypatch, key: str, url: str = URL, app_url: str = "") -> None:
    monkeypatch.setattr(invite_mod, "get_settings",
                        lambda: SimpleNamespace(supabase_service_role_key=key, supabase_url=url, app_url=app_url))


def test_headers_for_each_kind_of_key():
    assert auth_headers(LEGACY) == {"apikey": LEGACY, "Authorization": f"Bearer {LEGACY}"}
    assert auth_headers(SECRET) == {"apikey": SECRET}  # never as a Bearer token


def test_legacy_service_role_key(monkeypatch, calls):
    use_key(monkeypatch, LEGACY)
    assert send_invite("new@ex.edu") is True
    (call,) = calls.made
    assert call["url"] == f"{URL}/auth/v1/invite" and call["json"] == {"email": "new@ex.edu"}
    assert call["headers"]["Authorization"] == f"Bearer {LEGACY}"


def test_new_secret_key_is_sent_as_apikey_only(monkeypatch, calls):
    use_key(monkeypatch, SECRET)
    assert send_invite("new@ex.edu") is True
    (call,) = calls.made
    assert call["headers"] == {"apikey": SECRET}


def test_the_link_lands_on_app_url_when_set(monkeypatch, calls):
    use_key(monkeypatch, SECRET, app_url="https://compute-wise.vercel.app")
    assert send_invite("new@ex.edu") is True
    assert calls.made[0]["params"] == {"redirect_to": "https://compute-wise.vercel.app"}


def test_no_redirect_without_app_url(monkeypatch, calls):
    use_key(monkeypatch, SECRET)
    assert send_invite("new@ex.edu") is True
    assert calls.made[0]["params"] == {}  # Supabase falls back to its Site URL


def test_a_pasted_key_with_spaces_still_works(monkeypatch, calls):
    use_key(monkeypatch, f"  {SECRET}\n")
    assert send_invite("new@ex.edu") is True
    assert calls.made[0]["headers"] == {"apikey": SECRET}


@pytest.mark.parametrize("key, url", [("", URL), ("   ", URL), (SECRET, "")])
def test_nothing_is_sent_without_a_key_or_url(monkeypatch, calls, key, url):
    use_key(monkeypatch, key, url)
    assert send_invite("new@ex.edu") is False
    assert calls.made == []


@pytest.mark.parametrize("status", [401, 422, 429, 500])
def test_a_refusal_is_reported_as_not_invited(monkeypatch, calls, status, caplog):
    use_key(monkeypatch, SECRET)
    calls.answer["status"] = status
    # Alembic's fileConfig (run when the test database is built) disables loggers that
    # already exist, this one included; outside the tests it is on.
    monkeypatch.setattr(logging.getLogger("app.core.invite"), "disabled", False)
    with caplog.at_level(logging.WARNING, logger="app.core.invite"):
        assert send_invite("new@ex.edu") is False
    assert f"Supabase invite returned {status}" in caplog.text  # the line to look for in Vercel's logs


def test_supabase_unreachable_is_reported_as_not_invited(monkeypatch):
    use_key(monkeypatch, SECRET)

    def down(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(invite_mod.httpx, "post", down)
    assert send_invite("new@ex.edu") is False
