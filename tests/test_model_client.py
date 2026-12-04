import asyncio
import json

import pytest

from app import model_client
from app.agent import TOOLS
from app.model_client import MAX_REQUEST_BYTES, MODEL_OUTPUT_LIMIT, ModelFailure, OpenAIModel


class Response:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload


class Client:
    def __init__(self, response):
        self.response, self.sent = response, []

    async def post(self, url, content, headers):
        self.sent.append(json.loads(content))
        return self.response


def payload(**message):
    return {"model": "m", "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            "choices": [{"finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                         "message": {"content": None, **message}}]}


def test_limits_and_request_flags():
    assert MAX_REQUEST_BYTES == 48000 and MODEL_OUTPUT_LIMIT == 900
    client = Client(Response(payload(content="{}")))
    turn = asyncio.run(OpenAIModel(client, "m", None).complete([{"role": "user", "content": "hi"}], TOOLS, "none"))
    body = client.sent[0]
    assert body["store"] is False and body["max_completion_tokens"] == 900
    assert body["tool_choice"] == "none" and body["parallel_tool_calls"] is True
    assert body["reasoning_effort"] == "none"
    assert turn.content == "{}" and (turn.input_tokens, turn.output_tokens) == (100, 20)


def test_tool_calls_are_parsed():
    call = {"id": "c1", "type": "function", "function": {"name": "rank", "arguments": "{}"}}
    client = Client(Response(payload(tool_calls=[call, {**call, "id": "c2"}])))
    turn = asyncio.run(OpenAIModel(client, "m", None).complete([], TOOLS))
    assert [c.id for c in turn.calls] == ["c1", "c2"]


def test_oversized_requests_are_refused_before_sending():
    client = Client(Response(payload(content="{}")))
    big = [{"role": "user", "content": "x" * (MAX_REQUEST_BYTES + 1)}]
    with pytest.raises(ModelFailure, match="model_input_limit") as raised:
        asyncio.run(OpenAIModel(client, "m", None).complete(big, TOOLS))
    assert client.sent == [] and raised.value.may_be_billed is False


def test_http_errors_are_not_retried_and_not_billed():
    client = Client(Response({}, 429))
    with pytest.raises(ModelFailure, match="model_quota") as raised:
        asyncio.run(OpenAIModel(client, "m", None).complete([], TOOLS))
    assert len(client.sent) == 1 and raised.value.may_be_billed is False


def test_unreadable_responses_may_have_been_billed():
    client = Client(Response({"choices": []}))
    with pytest.raises(ModelFailure, match="invalid_model_response") as raised:
        asyncio.run(OpenAIModel(client, "m", None).complete([], TOOLS))
    assert raised.value.may_be_billed is True


def test_live_model_stays_off_without_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("PROPINTEL_OPENAI_API_KEY", "k")
    monkeypatch.setenv("PROPINTEL_OPENAI_MODEL", "m")
    monkeypatch.delenv("PROPINTEL_ENABLE_LIVE_MODEL", raising=False)

    async def attempt():
        async with model_client.open_model():
            pass

    with pytest.raises(ModelFailure, match="model_not_configured"):
        asyncio.run(attempt())


def test_failures_are_logged_with_status_and_openai_details_but_no_prompt(caplog):
    secret_prompt = "SECRET-PROMPT-TEXT"
    body = {"error": {"type": "invalid_request_error", "code": None, "param": "reasoning_effort",
                      "message": "Unsupported value:\n 'x' is not supported."}}
    client = Client(Response(body, 404))
    with caplog.at_level("WARNING", logger="propintel.model"):
        with pytest.raises(ModelFailure, match="model_unavailable"):
            asyncio.run(OpenAIModel(client, "gpt-x", None).complete([{"role": "user", "content": secret_prompt}], TOOLS))
    line = caplog.text
    assert "failure=model_unavailable" in line and "status=404" in line
    assert "type=invalid_request_error" in line and "param=reasoning_effort" in line
    assert "message=\"Unsupported value: 'x' is not supported.\"" in line
    assert secret_prompt not in line


def test_quota_errors_are_logged_as_quota(caplog):
    client = Client(Response({"error": {"type": "insufficient_quota", "code": "insufficient_quota"}}, 429))
    with caplog.at_level("WARNING", logger="propintel.model"):
        with pytest.raises(ModelFailure, match="model_quota"):
            asyncio.run(OpenAIModel(client, "m", None).complete([], TOOLS))
    assert "failure=model_quota" in caplog.text and "code=insufficient_quota" in caplog.text
