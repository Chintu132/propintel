"""Every analytics tool, defined once. The AI analyst's tool list and the MCP server's are both built from here."""
from dataclasses import dataclass

from app import analytics

_SCOPE = {
    "type": "object", "description": "Where to look. level portfolio takes no ids; region and property need ids.",
    "properties": {"level": {"type": "string", "enum": ["portfolio", "region", "property"]},
                   "ids": {"type": "array", "items": {"type": "string"}}},
}
_METRIC_IDS = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 6,
               "description": "Metric ids from the metric list."}
_MONTH = {"type": "string", "description": "YYYY-MM"}
_PROPERTY = {"type": "string"}


@dataclass(frozen=True)
class Tool:
    name: str  # also the name of the Analytics method
    description: str
    properties: dict
    args: type | None  # the model that checks the arguments before anything runs
    required: tuple = ()
    for_agent: bool = True  # False: MCP only, because the agent already has it in its prompt

    @property
    def schema(self):
        return {"type": "object", "properties": self.properties, "required": list(self.required), "additionalProperties": False}


TOOLS = (
    Tool("catalog", "Regions, properties, months and metric definitions. Call it first to get valid ids.", {}, None, for_agent=False),
    Tool("metrics", "Metric values for a scope in one month or a month range; can group by region or property and split by month.",
         {"metric_ids": _METRIC_IDS, "scope": _SCOPE, "month": _MONTH, "start": _MONTH, "end": _MONTH,
          "group_by": {"type": "string", "enum": ["none", "region", "property"]}, "by_month": {"type": "boolean"}},
         analytics.MetricsArgs, ("metric_ids",)),
    Tool("rank", "Rank properties or regions on one metric in a month (best or worst first). Includes the portfolio value and "
         "the change from the prior month.",
         {"metric_id": {"type": "string"}, "level": {"type": "string", "enum": ["property", "region"]}, "month": _MONTH,
          "order": {"type": "string", "enum": ["best", "worst"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 24}},
         analytics.RankArgs, ("metric_id",)),
    Tool("trend", "Month by month values of up to 6 metrics for one scope (default: all 18 months).",
         {"metric_ids": _METRIC_IDS, "scope": _SCOPE, "start": _MONTH, "end": _MONTH}, analytics.TrendArgs, ("metric_ids",)),
    Tool("compare", "Compare scopes in one month (give scopes, 2 or more) or compare months for one scope (give months, 2 or "
         "more, and scope).",
         {"metric_ids": _METRIC_IDS, "scopes": {"type": "array", "items": _SCOPE}, "month": _MONTH,
          "months": {"type": "array", "items": _MONTH}, "scope": _SCOPE}, analytics.CompareArgs, ("metric_ids",)),
    Tool("what_changed", "Driver changes between two months for a scope, with plain-language findings and the properties that "
         "contributed most. Use it for 'why' questions.",
         {"scope": _SCOPE, "from_month": _MONTH, "to_month": _MONTH}, analytics.WhatChangedArgs, ("from_month", "to_month")),
    Tool("watchlist", "Properties that trip the attention rules in a month, with reasons.", {"month": _MONTH}, analytics.WatchlistArgs),
    Tool("property_profile", "KPIs, 12-month trends, unit mix, expirations and make-ready queue for one property.",
         {"property_id": _PROPERTY, "month": _MONTH}, analytics.ProfileArgs, ("property_id",)),
    Tool("upcoming_expirations", "Leases ending in the next 30, 60 or 90 days after a month end, with status.",
         {"scope": _SCOPE, "month": _MONTH, "days": {"type": "integer", "enum": [30, 60, 90]}}, analytics.ExpirationsArgs),
    Tool("triage_summary", "Resident tickets opened in a month: counts by category and by community, urgent and waiting for review.",
         {"scope": _SCOPE, "month": _MONTH}, analytics.TriageSummaryArgs),
    Tool("peer_group", "The five communities most like one community (class, age, size, rent level, unit mix), and why.",
         {"property_id": _PROPERTY, "month": _MONTH}, analytics.PeersArgs, ("property_id",)),
    Tool("recommended_actions", "What to do first: gaps to the peer median as ranked actions with their arithmetic. Leave out "
         "property_id for the top action of every community.",
         {"property_id": _PROPERTY, "month": _MONTH}, analytics.ActionsArgs),
)
BY_NAME = {tool.name: tool for tool in TOOLS}
AGENT_TOOLS = tuple(tool.name for tool in TOOLS if tool.for_agent)


def openai_tools():
    return [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
            for t in TOOLS if t.for_agent]
