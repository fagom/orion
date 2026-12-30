"""Read-only client for the OpenAlgo REST API (`/api/v1/`).

Orion never trades through OpenAlgo: every decision and every (paper) fill
happens inside Orion. This client therefore talks plain HTTP to an explicit
allowlist of read endpoints and refuses everything else before a request is
built. The `openalgo` SDK's `api` object (which carries `placeorder`,
`analyzertoggle`, ...) is deliberately never instantiated; only its `ta`
indicator library is used, in orion.quant.
"""

from __future__ import annotations

from typing import Any

import httpx

from orion.settings import Settings, get_settings

#: Every OpenAlgo path Orion may call. Market data, symbols, options analytics,
#: calendar, sector/portfolio analytics, the charges calculator, and account
#: reads (funds, positions, trades) for the account guard. Nothing
#: that places, modifies or cancels orders, closes positions, or flips the
#: instance's analyzer (sandbox) mode belongs here.
READ_ONLY_ENDPOINTS: frozenset[str] = frozenset(
    {
        "ping",
        "quotes",
        "multiquotes",
        "depth",
        "history",
        "expiredhistory",  # minute history of expired options (custom read-only endpoint, Dhan rolling data)
        "intervals",
        "symbol",
        "search",
        "expiry",
        "optionsymbol",
        "optionchain",
        "optiongreeks",
        "multioptiongreeks",
        "syntheticfuture",
        "market/holidays",
        "market/timings",
        "sectorrotation",
        "portfolio/backtest",
        "portfolio/tearsheet",
        "charges",
        # Account reads for the account guard (balance, day P&L). Read-only: nothing here changes the account.
        "funds",
        "positionbook",
        "tradebook",
        "holdings",
    }
)


class ForbiddenEndpointError(PermissionError):
    """Raised when code asks for an OpenAlgo endpoint outside the read allowlist."""


class OpenAlgoError(RuntimeError):
    """OpenAlgo answered, but not with a usable success payload."""

    def __init__(self, endpoint: str, status_code: int, message: str):
        super().__init__(f"OpenAlgo /{endpoint} failed ({status_code}): {message}")
        self.endpoint = endpoint
        self.status_code = status_code


#: Everything that means "no answer to use right now": an error answer, or none at all (timeout, connection lost).
#: `call` lets network errors through as they are, so a caller that must carry on has to catch both.
UNAVAILABLE = (OpenAlgoError, httpx.TransportError)


class OpenAlgoReadClient:
    def __init__(self, settings: Settings | None = None, *, transport: httpx.BaseTransport | None = None,
                 host: str | None = None, api_key: str | None = None):
        """`host` and `api_key` point the client at another OpenAlgo instance (see `crypto_client`)."""
        settings = settings or get_settings()
        self._api_key = api_key if api_key is not None else settings.openalgo_api_key.get_secret_value()
        self.host = (host or settings.openalgo_host).rstrip("/")
        self._http = httpx.Client(
            base_url=self.host + "/api/v1/",
            timeout=settings.openalgo_timeout_s,
            transport=transport,
            headers={"User-Agent": "orion-firm/0.1"},
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OpenAlgoReadClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- core ---------------------------------------------------------------

    def call(self, endpoint: str, payload: dict[str, Any] | None = None) -> Any:
        """POST to an allowlisted endpoint and return its `data` field."""
        endpoint = endpoint.strip("/")
        if endpoint not in READ_ONLY_ENDPOINTS:
            raise ForbiddenEndpointError(
                f"OpenAlgo endpoint '/{endpoint}' is not on Orion's read-only allowlist"
            )
        body = {**(payload or {}), "apikey": self._api_key}
        resp = self._http.post(endpoint, json=body)
        try:
            parsed = resp.json()
        except ValueError:
            raise OpenAlgoError(endpoint, resp.status_code, resp.text[:200]) from None
        if resp.status_code != 200 or parsed.get("status") != "success":
            message = parsed.get("message") or parsed.get("error") or resp.text[:200]
            raise OpenAlgoError(endpoint, resp.status_code, str(message))
        return parsed.get("data", parsed)

    # -- typed helpers --------------------------------------------------------

    def history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        return self.call(
            "history",
            {
                "symbol": symbol,
                "exchange": exchange,
                "interval": interval,
                "start_date": start_date,
                "end_date": end_date,
            },
        )

    def quotes(self, symbol: str, exchange: str) -> dict[str, Any]:
        return self.call("quotes", {"symbol": symbol, "exchange": exchange})

    def multiquotes(self, symbols: list[tuple[str, str]]) -> Any:
        return self.call(
            "multiquotes", {"symbols": [{"symbol": s, "exchange": e} for s, e in symbols]}
        )

    def search(self, query: str, exchange: str | None = None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"query": query}
        if exchange:
            payload["exchange"] = exchange
        return self.call("search", payload)

    def holidays(self, year: int) -> Any:
        return self.call("market/holidays", {"year": year})

    def timings(self, date: str) -> Any:
        return self.call("market/timings", {"date": date})


def crypto_configured(settings: Settings | None = None) -> bool:
    return bool((settings or get_settings()).crypto_openalgo_api_key.get_secret_value())


def crypto_client(settings: Settings | None = None, *, transport: httpx.BaseTransport | None = None
                  ) -> OpenAlgoReadClient:
    """A read-only client for the crypto OpenAlgo instance (exchange CRYPTO), same allowlist as the main one."""
    settings = settings or get_settings()
    return OpenAlgoReadClient(settings, transport=transport, host=settings.crypto_openalgo_host,
                              api_key=settings.crypto_openalgo_api_key.get_secret_value())


def as_float(v) -> float | None:
    """OpenAlgo account fields arrive as strings ("320.66")."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
