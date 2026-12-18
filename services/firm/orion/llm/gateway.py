"""Provider-neutral LLM gateway (Paperclip's adapter idea, reduced to what agents need).

Every agent call is one request that must return JSON matching a schema.
Adapters report token usage; cost is computed here from a per-model price
table so budgets are enforced the same way whatever the provider.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

# USD per million tokens: input, output, cache read, cache write (5-minute).
# Source: Anthropic price list (claude-api skill, cached 2026-11-03).
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}

#: Models that accept the server-side refusal fallback (Haiku 5.5 does not).
FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5"}


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


def cost_usd(model: str, usage: Usage) -> float:
    rates = PRICES.get(model)
    if rates is None:
        return 0.0
    i, o, cr, cw = rates
    return round(
        (usage.input_tokens * i + usage.output_tokens * o + usage.cache_read_tokens * cr
         + usage.cache_write_tokens * cw) / 1_000_000,
        6,
    )


@dataclass(frozen=True)
class LlmResult:
    data: dict[str, Any]
    usage: Usage
    model: str
    latency_ms: int


class LlmError(RuntimeError):
    def __init__(self, message: str, usage: Usage | None = None):
        super().__init__(message)
        self.usage = usage or Usage()


class LlmAdapter(Protocol):
    provider: str

    def complete_json(
        self, *, model: str, system: str, user: str, schema: dict[str, Any], effort: str, max_tokens: int
    ) -> LlmResult: ...


class AnthropicAdapter:
    provider = "anthropic"

    def __init__(self, api_key: str | None = None):
        import anthropic

        self._anthropic = anthropic
        self._client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()

    def complete_json(self, *, model, system, user, schema, effort, max_tokens) -> LlmResult:
        anthropic = self._anthropic
        params: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            # Stable system prompt first, so the prefix caches across calls.
            "system": system,
            "cache_control": {"type": "ephemeral"},
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        }
        started = time.monotonic()
        try:
            if model in FALLBACK_MODELS:
                resp = self._client.beta.messages.create(
                    **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                resp = self._client.messages.create(**params)
        except anthropic.RateLimitError as e:
            raise LlmError(f"Rate limited by Anthropic: {e.message}") from None
        except anthropic.APIStatusError as e:
            raise LlmError(f"Anthropic API error {e.status_code}: {e.message}") from None
        except anthropic.APIConnectionError:
            raise LlmError("Could not reach the Anthropic API") from None

        u = resp.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        latency = int((time.monotonic() - started) * 1000)
        if resp.stop_reason == "refusal":
            raise LlmError("The model declined to answer", usage)
        if resp.stop_reason == "max_tokens":
            raise LlmError("Response hit max_tokens before the verdict was complete", usage)
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if text is None:
            raise LlmError("No text block in response", usage)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LlmError(f"Response was not valid JSON: {e}", usage) from None
        return LlmResult(data, usage, resp.model, latency)


class FakeAdapter:
    """Scripted adapter for tests and cost-free replays. `respond(model, system, user) -> dict`."""

    provider = "fake"

    def __init__(self, respond: Callable[[str, str, str], dict[str, Any]]):
        self.respond = respond
        self.calls: list[dict[str, Any]] = []

    def complete_json(self, *, model, system, user, schema, effort, max_tokens) -> LlmResult:
        self.calls.append({"model": model, "system": system, "user": user, "schema": schema})
        data = self.respond(model, system, user)
        if isinstance(data, Exception):
            raise data
        return LlmResult(data, Usage(input_tokens=1500, output_tokens=150), model, 1)


class Gateway:
    def __init__(self, adapters: dict[str, LlmAdapter]):
        self.adapters = adapters

    def complete_json(self, provider: str, **kwargs) -> LlmResult:
        adapter = self.adapters.get(provider)
        if adapter is None:
            raise LlmError(f"Provider '{provider}' is not configured")
        return adapter.complete_json(**kwargs)
