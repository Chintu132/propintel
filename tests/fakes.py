"""A scripted stand-in for the model. No network, no key, deterministic."""
from contextlib import asynccontextmanager
from decimal import Decimal
import json

from app.model_client import FunctionCall, ModelFailure, ModelTurn

INPUT_TOKENS = 1200
OUTPUT_TOKENS = 150


def tool(name, call_id=None, **arguments):
    return FunctionCall(call_id or f"call_{name}", name, json.dumps(arguments))


def raw_tool(name, text, call_id="call_raw"):
    return FunctionCall(call_id, name, text)


def turn(calls=(), content=None, input_tokens=INPUT_TOKENS, output_tokens=OUTPUT_TOKENS, error=None):
    return ModelTurn(model="fake-model", content=content, calls=tuple(calls), input_tokens=input_tokens,
                     cached_tokens=0, output_tokens=output_tokens, error=error, request_bytes=0)


def answer(text, evidence_ids=(), chart=None, follow_ups=()):
    return json.dumps({"answer_markdown": text, "evidence_ids": list(evidence_ids), "chart": chart,
                       "follow_ups": list(follow_ups)})


def tool_results(messages):
    """The tool messages so far, decoded."""
    return [json.loads(m["content"]) for m in messages if m["role"] == "tool"]


def evidence_ids(messages):
    return [r["evidence_id"] for r in tool_results(messages) if "evidence_id" in r]


def last_result(messages):
    return tool_results(messages)[-1]


class FakeModel:
    """Plays a script. Each step is a ModelTurn, a ModelFailure to raise, or a function(messages) -> either."""

    model = "fake-model"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []  # (messages as sent, tool_choice) for each call
        self.calls = 0

    async def complete(self, messages, tools, tool_choice="auto"):
        self.requests.append((json.loads(json.dumps(messages)), tool_choice))
        if self.calls >= len(self.steps):
            raise AssertionError("the script ran out of steps")
        step = self.steps[self.calls]
        self.calls += 1
        if callable(step):
            step = step(messages)
        if isinstance(step, Exception):
            raise step
        return step


def factory_for(model):
    @asynccontextmanager
    async def open_it():
        yield model
    return open_it


def fmt_pct(value):
    return f"{Decimal(str(value)).quantize(Decimal('0.1'), rounding='ROUND_HALF_UP')}%"
