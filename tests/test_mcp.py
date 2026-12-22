"""An MCP client must get the same numbers and evidence ids as the web API, for every tool."""
import asyncio
import json
import os
import sys

from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session as connect
import pytest

from app import mcp_server
from app.agent import TOOLS as AGENT_TOOLS
from app.analytics import Analytics, Unavailable
from app.main import create_app
from app.tools import TOOLS

SCOPE = {"level": "property", "ids": ["cedar-commons"]}
CASES = {
    "catalog": ({}, "/api/catalog"),
    "metrics": ({"metric_ids": ["occupancy_pct"], "scope": SCOPE}, "/api/metrics?metric_ids=occupancy_pct&level=property&ids=cedar-commons"),
    "rank": ({"metric_id": "delinquency_pct", "limit": 5}, "/api/rank?metric_id=delinquency_pct&limit=5"),
    "trend": ({"metric_ids": ["collections_pct"]}, "/api/trend?metric_ids=collections_pct"),
    "compare": ({"metric_ids": ["occupancy_pct"], "scopes": [{"level": "portfolio"}, SCOPE]},
                "/api/compare?metric_ids=occupancy_pct&scopes=portfolio,property:cedar-commons"),
    "what_changed": ({"scope": SCOPE, "from_month": "2026-03", "to_month": "2026-06"},
                     "/api/what-changed?from_month=2026-03&to_month=2026-06&level=property&ids=cedar-commons"),
    "watchlist": ({"month": "2026-05"}, "/api/watchlist?month=2026-05"),
    "property_profile": ({"property_id": "harbor-point"}, "/api/property/harbor-point"),
    "upcoming_expirations": ({"scope": SCOPE, "days": 60}, "/api/expirations?level=property&ids=cedar-commons&days=60"),
    "triage_summary": ({"scope": SCOPE}, "/api/triage/summary?level=property&ids=cedar-commons"),
    "peer_group": ({"property_id": "harbor-point"}, "/api/peers/harbor-point"),
    "recommended_actions": ({"property_id": "harbor-point"}, "/api/actions?property_id=harbor-point"),
}


def test_every_tool_matches_the_api(settings):
    async def ask_all():
        async with connect(mcp_server.make_server(Analytics(settings.reader_dsn))) as client:
            listed = (await client.list_tools()).tools
            return listed, {name: await client.call_tool(name, args) for name, (args, _) in CASES.items()}

    listed, results = asyncio.run(ask_all())
    assert {t.name for t in listed} == set(CASES) == {t.name for t in TOOLS}
    assert all(t.annotations.readOnlyHint and not t.annotations.destructiveHint for t in listed)
    api = TestClient(create_app(settings))
    for name, (_, path) in CASES.items():
        expected = api.get(path).json()
        assert not results[name].isError, results[name].content
        assert results[name].structuredContent == expected == json.loads(results[name].content[0].text), name
        assert expected["evidence_id"].startswith("ev-")


def test_the_agent_and_the_server_share_one_definition():
    shared = {t["function"]["name"]: t["function"] for t in AGENT_TOOLS}
    for tool in TOOLS:
        assert hasattr(Analytics, tool.name)
        if tool.args:  # the schema a model sees never offers an argument the code would refuse
            assert set(tool.properties) <= set(tool.args.model_fields), tool.name
        if tool.for_agent:
            assert shared[tool.name]["parameters"] == tool.schema and shared[tool.name]["description"] == tool.description
    assert not any("queue" in t.name or "propos" in t.name for t in TOOLS)  # no ticket text and nothing that writes


@pytest.mark.parametrize("name, args, words", [
    ("drop_table", {}, "Unknown"), ("rank", {"metric_id": "nope"}, "nope"), ("peer_group", {"property_id": "x"}, "x"),
    ("rank", {}, "metric_id"), ("watchlist", {"month": "2026-06", "sql": "x"}, "sql")])
def test_bad_calls_come_back_as_tool_errors(settings, name, args, words):
    async def call():
        async with connect(mcp_server.make_server(Analytics(settings.reader_dsn))) as client:
            return await client.call_tool(name, args)
    result = asyncio.run(call())
    assert result.isError and words in result.content[0].text


def test_failures_and_slow_tools_give_no_internal_details(monkeypatch):
    class Broken:
        def call(self, name, args):
            if name == "watchlist":
                import time
                time.sleep(0.5)
            raise Unavailable("host=secret-host") if name == "rank" else RuntimeError("password=secret")

    monkeypatch.setattr(mcp_server, "TOOL_DEADLINE_SECONDS", 0.1)

    async def call():
        async with connect(mcp_server.make_server(Broken())) as client:
            return [(await client.call_tool(n, {})).content[0].text for n in ("watchlist", "rank", "trend")]
    texts = asyncio.run(call())
    assert "time limit" in texts[0] and "database" in texts[1] and not any("secret" in t for t in texts)


def test_the_real_server_works_over_stdio(settings):
    async def call():
        params = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"],
                                       env={**os.environ, "PROPINTEL_READER_DSN": settings.reader_dsn})
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
            await client.initialize()
            return await client.call_tool("recommended_actions", {"property_id": "cedar-commons"})
    result = asyncio.run(call())
    assert result.structuredContent == json.loads(json.dumps(
        Analytics(settings.reader_dsn).recommended_actions(property_id="cedar-commons"), default=str))
