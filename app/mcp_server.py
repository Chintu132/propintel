"""PropIntel as an MCP server, so Claude Desktop or any MCP client can query the portfolio directly.

    python -m app.mcp_server        runs over stdio (needs PROPINTEL_READER_DSN)

It exposes the same eight analytics tools the AI analyst uses, plus the catalog. Every call goes through
app/analytics.py, so arguments are validated the same way and queries run under the read-only role.
It calls no model of its own, so it never spends the AI budget.

It is read-only on purpose. Proposing follow-ups stays in the web analyst, where the person who approves them
sees the queue; an MCP client's model should not be able to add to it.
"""
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from app.agent import compact_result
from app.analytics import Analytics, AnalyticsError, Unavailable
from app.config import Settings

# Bigger than what the in-app model sees, since the client decides what to keep.
MAX_RESULT_BYTES = 20000

INSTRUCTIONS = """PropIntel holds a synthetic, fictional multifamily portfolio: 24 communities across regions, 18 months
of operating metrics (occupancy, delinquency, leasing, renewals, turn times, rents). Call catalog first to get property,
region and metric ids and the months covered. Every result carries an evidence_id; quote numbers exactly as returned
and cite the evidence id. Nothing here is about real companies."""

Level = Literal["portfolio", "region", "property"]
Month = Annotated[str, Field(pattern=r"^\d{4}-\d{2}$", description="YYYY-MM")]
MetricIds = Annotated[list[str], Field(min_length=1, max_length=6, description="Metric ids from catalog")]
Ids = Annotated[list[str] | None, Field(description="Region or property ids; leave empty for the portfolio")]


class Scope(BaseModel):
    level: Level
    ids: list[str] = []


def _scope(level, ids):
    return {"level": level, "ids": ids or []}


def _clean(values):
    return {k: v for k, v in values.items() if v is not None}


def build(analytics):
    """The server with its tools, using the given analytics layer (tests pass their own)."""
    server = MCPServer("PropIntel", instructions=INSTRUCTIONS, version="0.1.0")

    def call(name, args):
        try:
            return compact_result(analytics.call(name, args), MAX_RESULT_BYTES)
        except AnalyticsError as error:
            raise ToolError(str(error)) from None
        except Unavailable:
            raise ToolError("The PropIntel data is unavailable right now.") from None

    @server.tool(structured_output=True)
    def catalog() -> dict[str, Any]:
        """Regions, properties (id, name, region, class, units), metric ids with definitions, and the months covered."""
        try:
            data = analytics.catalog()
        except Unavailable:
            raise ToolError("The PropIntel data is unavailable right now.") from None
        return {"latest_month": data["latest_month"], "months": data["months"], "regions": data["regions"],
                "properties": data["rows"],
                "metrics": [{"id": d["id"], "unit": d["unit"], "higher_is_better": d["higher_is_better"],
                             "definition": d["definition"]} for d in data["metric_definitions"]]}

    @server.tool(structured_output=True)
    def metrics(metric_ids: MetricIds, level: Level = "portfolio", ids: Ids = None, month: Month | None = None,
                start: Month | None = None, end: Month | None = None,
                group_by: Literal["none", "region", "property"] = "none", by_month: bool = False) -> dict[str, Any]:
        """Metric values for a scope in one month or a month range; can group by region or property and split by month."""
        return call("metrics", _clean({"metric_ids": metric_ids, "scope": _scope(level, ids), "month": month,
                                       "start": start, "end": end, "group_by": group_by, "by_month": by_month}))

    @server.tool(structured_output=True)
    def rank(metric_id: str, level: Literal["property", "region"] = "property", month: Month | None = None,
             order: Literal["best", "worst"] = "worst",
             limit: Annotated[int, Field(ge=1, le=24)] = 5) -> dict[str, Any]:
        """Rank properties or regions on one metric in a month, with the portfolio value and the change from the prior month."""
        return call("rank", _clean({"metric_id": metric_id, "level": level, "month": month, "order": order,
                                    "limit": limit}))

    @server.tool(structured_output=True)
    def trend(metric_ids: MetricIds, level: Level = "portfolio", ids: Ids = None, start: Month | None = None,
              end: Month | None = None) -> dict[str, Any]:
        """Month by month values of up to 6 metrics for one scope (default: every month covered)."""
        return call("trend", _clean({"metric_ids": metric_ids, "scope": _scope(level, ids), "start": start,
                                     "end": end}))

    @server.tool(structured_output=True)
    def compare_scopes(metric_ids: MetricIds, scopes: Annotated[list[Scope], Field(min_length=2)],
                       month: Month | None = None) -> dict[str, Any]:
        """Compare two or more scopes (portfolio, regions or properties) in one month."""
        return call("compare", _clean({"metric_ids": metric_ids, "scopes": [s.model_dump() for s in scopes],
                                       "month": month}))

    @server.tool(structured_output=True)
    def compare_months(metric_ids: MetricIds, months: Annotated[list[Month], Field(min_length=2)],
                       level: Level = "portfolio", ids: Ids = None) -> dict[str, Any]:
        """Compare two or more months for one scope."""
        return call("compare", {"metric_ids": metric_ids, "months": months, "scope": _scope(level, ids)})

    @server.tool(structured_output=True)
    def what_changed(from_month: Month, to_month: Month, level: Level = "portfolio", ids: Ids = None) -> dict[str, Any]:
        """What drove a change between two months, with plain-language findings and the biggest contributors.
        Use it for 'why' questions."""
        return call("what_changed", {"scope": _scope(level, ids), "from_month": from_month, "to_month": to_month})

    @server.tool(structured_output=True)
    def watchlist(month: Month | None = None) -> dict[str, Any]:
        """Properties that trip the attention rules in a month, with the reasons."""
        return call("watchlist", _clean({"month": month}))

    @server.tool(structured_output=True)
    def property_profile(property_id: str, month: Month | None = None) -> dict[str, Any]:
        """KPIs, 12-month trends, unit mix, lease expirations and make-ready queue for one property."""
        return call("property_profile", _clean({"property_id": property_id, "month": month}))

    @server.tool(structured_output=True)
    def upcoming_expirations(level: Level = "portfolio", ids: Ids = None, month: Month | None = None,
                             days: Literal[30, 60, 90] = 90) -> dict[str, Any]:
        """Leases ending in the next 30, 60 or 90 days after a month end, with their status."""
        return call("upcoming_expirations", _clean({"scope": _scope(level, ids), "month": month, "days": days}))

    return server


def main():
    settings = Settings.from_env()
    if not settings.reader_dsn:
        raise SystemExit("Set PROPINTEL_READER_DSN (the read-only connection string) first.")
    build(Analytics(settings.reader_dsn)).run("stdio")


if __name__ == "__main__":
    main()
