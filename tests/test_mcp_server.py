"""The MCP server: same tools and validation as the analyst, read-only, no model and no budget."""
import anyio
import pytest

pytest.importorskip("mcp")
from mcp import Client  # noqa: E402

from app.mcp_server import build  # noqa: E402

TOOLS = {"catalog", "metrics", "rank", "trend", "compare_scopes", "compare_months", "what_changed", "watchlist",
         "property_profile", "upcoming_expirations"}


def call(analytics, name, args=None):
    async def go():
        async with Client(build(analytics)) as client:
            return await client.call_tool(name, args or {})
    return anyio.run(go)


def test_the_tools_are_listed_with_schemas(analytics):
    async def go():
        async with Client(build(analytics)) as client:
            return (await client.list_tools()).tools
    tools = {t.name: t for t in anyio.run(go)}
    assert set(tools) == TOOLS
    assert "metric_ids" in tools["metrics"].input_schema["properties"]
    assert "propose_follow_up" not in tools  # read-only on purpose


def test_catalog_lists_properties_metrics_and_months(analytics):
    result = call(analytics, "catalog")
    assert not result.is_error
    data = result.structured_content
    assert data["latest_month"] == "2026-06" and len(data["properties"]) == 24
    assert any(m["id"] == "occupancy_pct" for m in data["metrics"])


def test_rank_matches_the_analytics_layer_exactly(analytics):
    result = call(analytics, "rank", {"metric_id": "delinquency_pct", "order": "worst", "limit": 3})
    direct = analytics.call("rank", {"metric_id": "delinquency_pct", "order": "worst", "limit": 3})
    data = result.structured_content
    assert data["evidence_id"] == direct["evidence_id"]
    assert [r["group_id"] for r in data["rows"]] == [r["group_id"] for r in direct["rows"]]
    assert data["rows"][0]["group_name"] == "Harbor Point" and "components" not in str(data)


def test_scopes_and_months_comparisons(analytics):
    places = call(analytics, "compare_scopes", {"metric_ids": ["occupancy_pct"], "scopes": [
        {"level": "portfolio"}, {"level": "property", "ids": ["cedar-commons"]}]})
    months = call(analytics, "compare_months", {"metric_ids": ["occupancy_pct"], "months": ["2026-03", "2026-06"],
                                                "level": "property", "ids": ["cedar-commons"]})
    assert not places.is_error and not months.is_error
    assert places.structured_content["evidence_id"] != months.structured_content["evidence_id"]


@pytest.mark.parametrize("name, args", [
    ("rank", {"metric_id": "not_a_metric"}),
    ("property_profile", {"property_id": "no-such-place"}),
    ("metrics", {"metric_ids": ["occupancy_pct"], "month": "2019-01"}),
])
def test_bad_arguments_come_back_as_tool_errors(analytics, name, args):
    result = call(analytics, name, args)
    assert result.is_error and result.content[0].text


def test_injection_text_is_just_an_unknown_id(analytics):
    result = call(analytics, "property_profile", {"property_id": "x'; DROP TABLE analytics.units; --"})
    assert result.is_error
    assert call(analytics, "catalog").structured_content["properties"]  # data still there


def test_main_needs_the_reader_dsn(monkeypatch):
    from app import mcp_server
    monkeypatch.delenv("PROPINTEL_READER_DSN", raising=False)
    with pytest.raises(SystemExit, match="PROPINTEL_READER_DSN"):
        mcp_server.main()
