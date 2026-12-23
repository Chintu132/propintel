from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app


@pytest.fixture(scope="module")
def client(settings):
    return TestClient(create_app(settings))


def test_health(client):
    assert client.get("/health").json() == {"status": "ready"}


def test_catalog(client):
    body = client.get("/api/catalog").json()
    assert len(body["rows"]) == 24 and body["latest_month"] == "2026-06"
    assert body["evidence_id"].startswith("ev-")


def test_metrics_endpoint(client):
    response = client.get("/api/metrics", params={
        "metric_ids": "occupancy_pct,delinquency_pct", "level": "property", "ids": "harbor-point",
        "month": "2026-06"})
    assert response.status_code == 200
    row = response.json()["rows"][0]
    assert row["scope"] == "Harbor Point" and 7 < row["delinquency_pct"] < 11
    grouped = client.get("/api/metrics", params={"metric_ids": "occupancy_pct", "group_by": "region",
                                                 "by_month": "true", "start": "2026-05", "end": "2026-06"}).json()
    assert len(grouped["rows"]) == 6


def test_other_endpoints(client):
    assert client.get("/api/rank", params={"metric_id": "delinquency_pct", "limit": 3}).json()["rows"][0][
        "group_id"] == "harbor-point"
    assert len(client.get("/api/trend", params={"metric_ids": "occupancy_pct"}).json()["rows"]) == 18
    compare = client.get("/api/compare", params={
        "metric_ids": "occupancy_pct", "scopes": "portfolio,region:lakeshore,property:harbor-point"}).json()
    assert [r["scope"] for r in compare["rows"]] == ["Portfolio", "Lakeshore", "Harbor Point"]
    assert client.get("/api/compare", params={"metric_ids": "occupancy_pct", "months": "2026-01,2026-06"}
                      ).json()["rows"][1]["month"] == "2026-06"
    changed = client.get("/api/what-changed", params={"from_month": "2026-01", "to_month": "2026-06",
                                                      "level": "property", "ids": "harbor-point"}).json()
    assert changed["findings"]
    assert client.get("/api/watchlist").json()["rows"]
    assert client.get("/api/property/summit-view").json()["property"]["name"] == "Summit View"
    assert client.get("/api/expirations", params={"days": 30}).json()["rows"]


@pytest.mark.parametrize("path, params", [
    ("/api/metrics", {"metric_ids": "nope"}),
    ("/api/metrics", {"metric_ids": "occupancy_pct", "month": "2030-01"}),
    ("/api/metrics", {"metric_ids": "a,b,c,d,e,f,g"}),
    ("/api/rank", {"metric_id": "occupancy_pct", "limit": 99}),
    ("/api/rank", {"metric_id": "occupancy_pct", "order": "sideways"}),
    ("/api/property/atlantis", {}),
    ("/api/expirations", {"days": 45}),
    ("/api/what-changed", {"from_month": "2026-06", "to_month": "2026-01"}),
    ("/api/compare", {"metric_ids": "occupancy_pct"}),
    ("/api/metrics", {"metric_ids": "occupancy_pct", "level": "property", "ids": "x'; DROP TABLE y; --"}),
])
def test_bad_requests_are_422_with_a_message(client, path, params):
    response = client.get(path, params=params)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str) and len(response.json()["detail"]) > 10


def test_missing_required_parameter_is_422(client):
    assert client.get("/api/metrics").status_code == 422


def test_data_endpoints_return_503_without_a_database():
    client = TestClient(create_app(Settings()))
    assert client.get("/api/catalog").status_code == 503
    assert client.get("/").status_code == 200


@pytest.mark.parametrize("path", ["/", "/static/main.js", "/static/triage.js", "/static/styles.css"])
def test_browsers_check_for_new_page_files(client, path):
    """After a release a returning visitor must not run scripts saved from the old one."""
    first = client.get(path)
    assert first.status_code == 200 and first.headers["cache-control"] == "no-cache"
    if path != "/":
        again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"
