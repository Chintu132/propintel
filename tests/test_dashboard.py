from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.scope import validate_request


def test_mixed_occupancy_projection_retains_each_explicit_measure():
    base = "For property a on 2026-06-30, give "
    catalog = {"a": "harbor"}
    assert validate_request(
        base + "occupancy, its numerator and denominator, and unpaid balance.", catalog
    ).occupancy_fields == {"occupancy_pct", "occupied_units", "rentable_units"}
    assert validate_request(
        base + "occupancy and rentable unit count and unpaid balance.", catalog
    ).occupancy_fields == {"occupancy_pct", "rentable_units"}
    assert validate_request(
        base + "occupied units, rentable units and the percentage, and unpaid balance.", catalog
    ).occupancy_fields == {"occupancy_pct", "occupied_units", "rentable_units"}


def test_dashboard_recordings_work_without_database_or_model():
    client = TestClient(create_app(Settings()))
    assert client.get("/").status_code == 200
    assert client.get("/api/catalog").status_code == 503
    recording = client.get("/api/recordings").json()
    assert recording["fixture"] == "mini-v1"
    assert len(recording["candidate_sha"]) == 40
    for example in recording["examples"]:
        answer = example["answer"]
        evidence = {result["evidence_id"]: result for result in answer["evidence"]}
        for claim in answer["claims"]:
            assert evidence[claim["evidence_id"]]["values"][claim["field"]] == claim["value"]


def test_dashboard_uses_reviewed_metrics_for_the_selected_snapshot(miniature, settings):
    _, reader_dsn = miniature
    client = TestClient(create_app(Settings(reader_dsn, settings.writer_dsn)))
    assert {"id": "a", "region": "harbor"} in client.get("/api/catalog").json()["properties"]
    params = {"as_of": "2026-06-30", "property_id": "a"}
    response = client.get("/api/dashboard", params=params)
    assert response.status_code == 200
    metrics = {result["metric"]: result for result in response.json()["metrics"]}
    assert set(metrics) == {"get_occupancy", "get_delinquency", "get_renewals", "get_make_ready"}
    assert all(result["status"] == "observed" for result in metrics.values())
    assert all(result["filters"]["as_of"] == params["as_of"] for result in metrics.values())
    assert metrics["get_renewals"]["filters"]["window_days"] == 30
    assert client.get("/api/dashboard", params=params | {"as_of": "2026-02-30"}).status_code == 422
