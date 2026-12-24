import httpx
import pytest
import respx

from orion.data.openalgo_client import (
    READ_ONLY_ENDPOINTS,
    ForbiddenEndpointError,
    OpenAlgoError,
    OpenAlgoReadClient,
)
from orion.settings import Settings

# Every mutating path in OpenAlgo's registered REST inventory (docs/api/README.md)
# plus the analyzer toggle and messaging fan-outs. None may ever be reachable.
MUTATING_ENDPOINTS = [
    "placeorder", "placesmartorder", "optionsorder", "optionsmultiorder", "basketorder",
    "splitorder", "modifyorder", "cancelorder", "cancelallorder", "closeposition",
    "placegttorder", "modifygttorder", "cancelgttorder",
    "analyzer/toggle",
    "strategy/start", "strategy/stop", "strategy/close_all", "strategy/close_leg",
    "telegram/notify", "telegram/broadcast", "whatsapp/notify", "slack/notify", "discord/notify",
]

HOST = "https://openalgo.test"


@pytest.fixture
def client():
    settings = Settings(openalgo_host=HOST, openalgo_api_key="k")  # type: ignore[arg-type]
    with OpenAlgoReadClient(settings) as c:
        yield c


@pytest.mark.parametrize("endpoint", MUTATING_ENDPOINTS)
def test_mutating_endpoints_are_refused_before_any_request(client, endpoint):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(url__startswith=HOST)
        with pytest.raises(ForbiddenEndpointError):
            client.call(endpoint, {"symbol": "SBIN"})
        assert not route.called


def test_allowlist_has_no_mutating_endpoint():
    assert READ_ONLY_ENDPOINTS.isdisjoint(MUTATING_ENDPOINTS)


@respx.mock
def test_history_sends_api_key_in_body_and_returns_data(client):
    route = respx.post(f"{HOST}/api/v1/history").mock(
        return_value=httpx.Response(200, json={"status": "success", "data": [{"close": 1.0}]})
    )
    rows = client.history("SBIN", "NSE", "5m", "2026-11-01", "2026-11-02")
    assert rows == [{"close": 1.0}]
    sent = route.calls.last.request
    assert b'"apikey":"k"' in sent.content.replace(b" ", b"")


@respx.mock
def test_error_payload_raises(client):
    respx.post(f"{HOST}/api/v1/quotes").mock(
        return_value=httpx.Response(403, json={"status": "error", "message": "Invalid openalgo apikey"})
    )
    with pytest.raises(OpenAlgoError, match="Invalid openalgo apikey"):
        client.quotes("SBIN", "NSE")


def test_crypto_client_uses_its_own_host_and_key_and_the_same_allowlist():
    import json

    from orion.data.openalgo_client import crypto_client, crypto_configured

    settings = Settings(openalgo_host=HOST, openalgo_api_key="main",  # type: ignore[arg-type]
                        crypto_openalgo_host="https://crypto.test/", crypto_openalgo_api_key="ck")
    assert crypto_configured(settings)
    assert not crypto_configured(Settings(_env_file=None, openalgo_api_key="main"))  # type: ignore[arg-type,call-arg]
    with respx.mock() as mock, crypto_client(settings) as c:
        route = mock.post("https://crypto.test/api/v1/quotes").respond(json={"status": "success", "data": {"ltp": 1}})
        assert c.quotes("BTCUSDFUT", "CRYPTO") == {"ltp": 1}
        assert json.loads(route.calls.last.request.content)["apikey"] == "ck"
        with pytest.raises(ForbiddenEndpointError):
            c.call("placeorder", {})
