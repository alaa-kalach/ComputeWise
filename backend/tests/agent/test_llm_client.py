"""The agent talks to OpenAI directly (not OpenRouter), with OPENAI_API_KEY and gpt-4o-mini."""

import openai
import pytest

from app.agent.llm import LLM


class _FakeOpenAI:
    made = []

    def __init__(self, **kwargs):
        _FakeOpenAI.made.append(kwargs)


def test_default_model_is_plain_gpt_4o_mini(monkeypatch):
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    assert LLM(use_cache=False).model == "gpt-4o-mini"


def test_openai_model_env_overrides_the_default(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "gpt-4.1-mini")
    assert LLM(use_cache=False).model == "gpt-4.1-mini"


def test_client_uses_openai_key_and_default_openai_url(monkeypatch):
    _FakeOpenAI.made.clear()
    monkeypatch.setattr(openai, "OpenAI", _FakeOpenAI)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-should-not-be-used")
    LLM(use_cache=False)._client_or_create()
    assert _FakeOpenAI.made == [{"api_key": "sk-test"}]  # no OpenRouter base_url


def test_missing_openai_key_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(openai, "OpenAI", _FakeOpenAI)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-not-enough")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        LLM(use_cache=False)._client_or_create()