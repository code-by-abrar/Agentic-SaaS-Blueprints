"""Shared helpers: request defaults, usage and cost, API errors."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import anthropic

from .config import FALLBACK_CAPABLE_MODELS, PRICES


def base_params(model: str, effort: str, max_tokens: int) -> dict[str, Any]:
    """Request settings for every Claude call."""
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "output_config": {"effort": effort},
    }
    if model in FALLBACK_CAPABLE_MODELS:
        # If a safety classifier declines the request, the API retries it on a
        # suitable fallback model inside the same call.
        params["betas"] = ["server-side-fallback-2026-07-01"]
        params["fallbacks"] = "default"
    return params


def _count(obj: Any, name: str) -> int:
    return (getattr(obj, name, 0) or 0) if obj is not None else 0


@dataclass
class Usage:
    """Tokens and estimated cost, summed over any number of API calls."""

    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    # Estimated cost in USD. None as soon as one call used a model with no known price.
    cost_usd: float | None = 0.0

    def add(self, response: Any, requested_model: str) -> None:
        u = getattr(response, "usage", None)
        fresh = _count(u, "input_tokens")
        output = _count(u, "output_tokens")
        cache_read = _count(u, "cache_read_input_tokens")
        cache_write = _count(u, "cache_creation_input_tokens")

        self.model_calls += 1
        self.input_tokens += fresh
        self.output_tokens += output
        self.cache_read_input_tokens += cache_read
        self.cache_creation_input_tokens += cache_write

        # With server-side fallbacks the answer can come from another model; price what actually ran.
        model = getattr(response, "model", None) or requested_model
        price = PRICES.get(model)
        if price is None or self.cost_usd is None:
            self.cost_usd = None
            return
        price = price.for_prompt(fresh + cache_read + cache_write)
        self.cost_usd += (
            fresh * price.input + cache_write * price.cache_write + cache_read * price.cache_read + output * price.output
        ) / 1_000_000

    def merge(self, other: Usage) -> None:
        for name in ("model_calls", "input_tokens", "output_tokens", "cache_read_input_tokens",
                     "cache_creation_input_tokens"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        if self.cost_usd is None or other.cost_usd is None:
            self.cost_usd = None
        else:
            self.cost_usd += other.cost_usd

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if data["cost_usd"] is not None:
            data["cost_usd"] = round(data["cost_usd"], 4)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Usage:
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


class AgentError(Exception):
    """A step could not finish. `code` says why; `status` is the HTTP status to return.

    `usage` carries the tokens of a model call that was paid for but couldn't be
    used (a refusal or a cut-off reply), so the project's cost stays accurate.
    """

    def __init__(self, code: str, message: str, status: int = 502, usage: Usage | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.usage = usage


def describe_api_error(exc: Exception) -> tuple[int, str] | None:
    """(HTTP status, message for people) for errors from the Claude API, or None for other errors.

    Most specific first: each failure gets its own status code and message.
    """
    if isinstance(exc, anthropic.AuthenticationError):
        return 500, "Claude API key is invalid. Check ANTHROPIC_API_KEY."
    if isinstance(exc, anthropic.RateLimitError):
        return 503, "The Claude API is rate limiting us. Please try again in a minute."
    if isinstance(exc, anthropic.APIStatusError):
        return 502, f"Claude API error ({exc.status_code}). Please try again."
    if isinstance(exc, anthropic.APIConnectionError):
        return 502, "Could not reach the Claude API. Please try again."
    if isinstance(exc, TypeError) and "authentication" in str(exc).lower():
        # The SDK raises this when no API key is configured at all.
        return 500, "No Claude API key found. Set ANTHROPIC_API_KEY in .env."
    return None
