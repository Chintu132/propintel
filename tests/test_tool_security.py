
import psycopg
import pytest

from app.metrics import MetricReader, MetricUnavailable
from app.tool_contracts import tool_definitions


@pytest.mark.parametrize(("name", "args"), [
    ("run_sql", {"as_of": "2026-06-30"}),
    ("get_occupancy", {"as_of": "2026-06-30", "property_id": "a'; DROP TABLE trace.steps;--"}),
    ("get_occupancy", {"as_of": 1782777600}),
    ("get_occupancy", {"as_of": "2026-02-30"}),
    ("get_occupancy", {"as_of": "2026-06-30", "sql": "SELECT 1"}),
    ("get_renewals", {"as_of": "2026-06-30", "window_days": 91}),
    ("get_renewals", {"as_of": "2026-06-30", "window_days": "30"}),
])
def test_invalid_input_rejected_before_opening_database(name, args):
    with pytest.raises(ValueError):
        MetricReader("").call(name, args)


def test_only_approved_tools_and_views_exposed(miniature):
    admin, dsn = miniature
    assert len(tool_definitions()) == 4
    with psycopg.connect(dsn) as reader:
        assert reader.execute("SELECT identity FROM analytics.metric_identity").fetchone() == ("mini-v1",)
        for query in (
            "SELECT * FROM analytics.dim_property",
            "DELETE FROM analytics.metric_properties",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), reader.transaction():
                reader.execute(query)
    with pytest.raises(MetricUnavailable, match="role rejected"):
        MetricReader(psycopg.conninfo.make_conninfo(
            dsn, user="propintel_admin", password=admin.info.password
        )).call(
            "get_occupancy", {"as_of": "2026-06-30"}
        )
