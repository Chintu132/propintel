
"""Single-provider transport with explicit opt-in and no retries."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import logging
import os
import re
from typing import Protocol

import httpx2


# Failures are logged with a short reason and OpenAI's error type/code only. No key, prompt or answer text.
log = logging.getLogger("propintel.model")

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
MAX_REQUEST_BYTES = 48000
MAX_METERED_INPUT = MAX_REQUEST_BYTES * 2
MODEL_OUTPUT_LIMIT = 900


class ModelFailure(RuntimeError):
    """A call that failed. may_be_billed is True when the provider may have processed the request."""

    def __init__(self, code, may_be_billed=False):
        super().__init__(code)
        self.may_be_billed = may_be_billed


@dataclass(frozen=True)
class FunctionCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelTurn:
    model: str
    content: str | None = None
    calls: tuple[FunctionCall, ...] = ()
    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: str | None = None
    error: str | None = None
    request_bytes: int | None = None


class ModelClient(Protocol):
    model: str

    async def complete(self, messages, tools, tool_choice="auto") -> ModelTurn: ...


def configured_rates():
    try:
        rates = tuple(Decimal(os.environ[name]) for name in (
            "PROPINTEL_INPUT_USD_PER_MILLION", "PROPINTEL_OUTPUT_USD_PER_MILLION",
        ))
        if all(rate.is_finite() and rate >= 0 for rate in rates):
            return rates
    except (KeyError, InvalidOperation):
        pass
    return None


def token_count(value):
    return value if type(value) is int and value >= 0 else None


def _openai_error(response):
    """OpenAI's error type and code, if the body has them (these never contain the key)."""
    try:
        error = (response.json() or {}).get("error") or {}
    except (ValueError, TypeError, AttributeError):
        return "type=? code=?"
    clean = lambda value: re.sub(r"[^A-Za-z0-9_.-]", "", str(value))[:60] if value is not None else "?"
    # OpenAI's message names the rejected field; keep it short and on one line.
    message = re.sub(r"\s+", " ", str(error.get("message") or ""))[:200].replace('"', "'")
    return (f"type={clean(error.get('type'))} code={clean(error.get('code'))} "
            f"param={clean(error.get('param'))} message=\"{message}\"")


class OpenAIModel:
    def __init__(self, client, model, rates):
        self.client = client
        self.model = model
        self.rates = rates

    async def complete(self, messages, tools, tool_choice="auto"):
        body = {
            "model": self.model, "messages": messages, "max_completion_tokens": MODEL_OUTPUT_LIMIT,
            "store": False, "service_tier": "default", "response_format": {"type": "json_object"},
            # No hidden reasoning: newer models only allow function tools here without it, and it keeps
            # every output token inside the 900-token cap that the budget reserves for.
            "reasoning_effort": os.getenv("PROPINTEL_REASONING_EFFORT", "none").strip() or "none",
        }
        if tools:
            body.update(tools=tools, tool_choice=tool_choice, parallel_tool_calls=True)
        encoded = json.dumps(body, separators=(",", ":")).encode()
        if len(encoded) > MAX_REQUEST_BYTES:
            raise ModelFailure("model_input_limit")
        try:
            async with asyncio.timeout(15):
                response = await self.client.post(
                    OPENAI_URL, content=encoded, headers={"Content-Type": "application/json"}
                )
        except (TimeoutError, httpx2.TimeoutException):
            log.warning("propintel.model failure=model_timeout model=%s", self.model)
            raise ModelFailure("model_timeout", may_be_billed=True) from None
        except httpx2.RequestError as error:
            log.warning("propintel.model failure=model_unavailable model=%s error=%s", self.model, type(error).__name__)
            raise ModelFailure("model_unavailable") from None
        if response.status_code != 200:
            reason = "model_quota" if response.status_code == 429 else "model_unavailable"
            log.warning("propintel.model failure=%s model=%s status=%s %s", reason, self.model,
                        response.status_code, _openai_error(response))
            raise ModelFailure(reason)
        try:
            turn = self._turn(response.json(), len(encoded))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            log.warning("propintel.model failure=invalid_model_response model=%s", self.model)
            raise ModelFailure("invalid_model_response", may_be_billed=True) from None
        if turn.error:
            log.warning("propintel.model failure=%s model=%s reported=%s", turn.error, self.model, turn.model)
        return turn

    def _turn(self, payload, request_bytes):
        usage = payload.get("usage") or {}
        inputs = token_count(usage.get("prompt_tokens"))
        cached = token_count((usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
        outputs = token_count(usage.get("completion_tokens"))
        estimate = None
        if self.rates and inputs is not None and outputs is not None:
            amount = (inputs * self.rates[0] + outputs * self.rates[1]) / 1_000_000
            estimate = str(amount.quantize(Decimal("0.00000001")))
        choice = payload["choices"][0]
        message = choice["message"]
        reported_model = payload.get("model")
        if not isinstance(reported_model, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", reported_model):
            raise ModelFailure("invalid_model_response", may_be_billed=True)
        evidence = {
            "model": reported_model, "input_tokens": inputs, "cached_tokens": cached,
            "output_tokens": outputs, "estimated_cost_usd": estimate, "request_bytes": request_bytes,
        }
        if re.search(r"-\d{4}-\d{2}-\d{2}$", self.model) and reported_model != self.model:
            return ModelTurn(**evidence, error="model_identity_mismatch")
        if (inputs is not None and inputs > MAX_METERED_INPUT
                or outputs is not None and outputs > MODEL_OUTPUT_LIMIT):
            return ModelTurn(**evidence, error="model_meter_limit")
        if choice["finish_reason"] == "length":
            return ModelTurn(**evidence, error="model_output_limit")
        if choice["finish_reason"] not in ("stop", "tool_calls") or message.get("refusal"):
            return ModelTurn(**evidence, error="invalid_model_response")
        calls = message.get("tool_calls") or []
        if (choice["finish_reason"] == "tool_calls") != bool(calls) or any(
            call.get("type") != "function" for call in calls
        ):
            return ModelTurn(**evidence, error="invalid_model_response")
        return ModelTurn(
            **evidence, content=message.get("content"), calls=tuple(
                FunctionCall(call["id"], call["function"]["name"], call["function"]["arguments"])
                for call in calls
            ),
        )


@asynccontextmanager
async def open_model():
    key = os.getenv("PROPINTEL_OPENAI_API_KEY", "").strip()
    model = os.getenv("PROPINTEL_OPENAI_MODEL", "").strip()
    if os.getenv("PROPINTEL_ENABLE_LIVE_MODEL") != "1" or not key or not model:
        raise ModelFailure("model_not_configured")
    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {key}"},
        timeout=10, trust_env=False, follow_redirects=False,
    ) as client:
        yield OpenAIModel(client, model, configured_rates())
