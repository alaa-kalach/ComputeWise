"""Fix 5: the account balance of each provider. Responses are the real shapes recorded by
scripts/balance_probe.py (docs/notes/balance_samples). No network, no key, no money."""

from decimal import Decimal as D

import httpx
import pytest

from app.adapters import AccountBalance, AdapterError, NotSupported, ProviderAdapter, ProviderUnavailable
from app.adapters.mock import WORLD, MockOpenRouterAdapter, MockRunPodAdapter
from app.adapters.openrouter import OpenRouterAdapter
from app.adapters.runpod import RunPodAdapter
from app.models import Provider


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------- OpenRouter
def test_openrouter_balance_is_credits_bought_minus_credits_used():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.headers["authorization"]))
        return httpx.Response(200, json={"data": {"total_credits": 5, "total_usage": 0.55979617}})

    got = OpenRouterAdapter("mgmt-key", client=client(handler)).fetch_balance()
    assert got == AccountBalance(D("4.4402"), prepaid=True)
    assert seen == [("GET", "/api/v1/credits", "Bearer mgmt-key")]


def test_openrouter_refuses_a_key_that_is_not_a_management_key():
    def handler(req):
        return httpx.Response(403, json={"error": {"code": 403, "message": "Only management keys can perform this operation"}})

    with pytest.raises(AdapterError):
        OpenRouterAdapter("normal-key", client=client(handler)).fetch_balance()


def test_openrouter_outage_is_retryable():
    with pytest.raises(ProviderUnavailable):
        OpenRouterAdapter("k", client=client(lambda req: httpx.Response(503, json={"error": {"message": "down"}}))).fetch_balance()


# ---------------------------------------------------------------- RunPod
def test_runpod_balance_is_the_balance_amount():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path))
        return httpx.Response(200, json={"balanceAmount": 9.9986344519, "billingMode": "PREPAID"})

    assert RunPodAdapter("rp-key", client=client(handler)).fetch_balance() == AccountBalance(D("9.9986"), prepaid=True)
    assert seen == [("GET", "/v2/billing/balance")]


def test_runpod_postpaid_account_is_marked_not_prepaid():
    def handler(req):
        return httpx.Response(200, json={"balanceAmount": 0, "billingMode": "POSTPAID"})

    assert RunPodAdapter("k", client=client(handler)).fetch_balance().prepaid is False


def test_runpod_key_without_billing_scope_is_an_adapter_error_not_an_outage():
    def handler(req):
        return httpx.Response(403, json={"title": "Forbidden", "status": 403, "detail": "access denied"})

    with pytest.raises(AdapterError) as e:
        RunPodAdapter("k", client=client(handler)).fetch_balance()
    assert not isinstance(e.value, ProviderUnavailable)


# ---------------------------------------------------------------- the mock and the default
def test_the_mock_adapters_report_the_world_balance():
    WORLD.reset()
    WORLD.balances[Provider.runpod] = D("12.5")
    assert MockRunPodAdapter("s").fetch_balance() == AccountBalance(D("12.5"), True)
    assert MockOpenRouterAdapter("s").fetch_balance() == AccountBalance(D("100000"), True)
    WORLD.postpaid.add(Provider.runpod)
    assert MockRunPodAdapter("s").fetch_balance().prepaid is False
    WORLD.reset()
    assert MockRunPodAdapter("s").fetch_balance().balance_usd == D("100000")


def test_the_mock_balance_fails_during_an_outage():
    WORLD.reset()
    WORLD.outage = True
    try:
        with pytest.raises(ProviderUnavailable):
            MockOpenRouterAdapter("s").fetch_balance()
    finally:
        WORLD.reset()


def test_an_adapter_that_cannot_read_a_balance_says_so():
    class Bare(ProviderAdapter):
        provider = Provider.runpod

        def issue(self, request): ...
        def revoke(self, external_ref): ...
        def fetch_usage(self, external_refs): ...
        def stop(self, external_ref): ...
        def resume(self, external_ref): ...

    with pytest.raises(NotSupported):
        Bare().fetch_balance()
