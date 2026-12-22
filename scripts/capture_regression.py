"""Save the API responses for the four planted stories, so later changes can prove they altered nothing.

    python -m scripts.capture_regression     rewrites tests/fixtures/story_responses.json

Needs PROPINTEL_READER_DSN and a seeded database. Only rerun it when a response is meant to change.
"""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "story_responses.json"
STORIES = {  # community -> the months its story runs between
    "harbor-point": ("2026-01", "2026-06"), "cedar-commons": ("2026-02", "2026-06"),
    "willow-creek-flats": ("2025-12", "2026-06"), "summit-view": ("2026-03", "2026-06"),
}
STORY_METRICS = ("occupancy_pct,delinquency_pct,avg_turn_days,renewal_conversion_3m_pct,"
                 "avg_new_effective_rent,concession_rate_pct")


def paths():
    found = ["/api/catalog", "/api/watchlist", "/api/what-changed?from_month=2026-01&to_month=2026-06",
             f"/api/metrics?metric_ids={STORY_METRICS}&group_by=region&components=true"]
    for metric in STORY_METRICS.split(","):
        found.append(f"/api/rank?metric_id={metric}&limit=24")
    for slug, (first, last) in STORIES.items():
        scope = f"level=property&ids={slug}"
        found += [
            f"/api/property/{slug}",
            f"/api/property/{slug}?month={first}",
            f"/api/what-changed?from_month={first}&to_month={last}&{scope}",
            f"/api/trend?metric_ids={STORY_METRICS}&{scope}",
            f"/api/expirations?days=90&{scope}",
            f"/api/compare?metric_ids={STORY_METRICS}&months={first},{last}&{scope}",
        ]
    return found


def capture(client):
    out = {}
    for path in paths():
        response = client.get(path)
        response.raise_for_status()
        out[path] = response.json()
    return out


if __name__ == "__main__":
    body = capture(TestClient(create_app(Settings.from_env())))
    FIXTURE.parent.mkdir(exist_ok=True)
    lines = [f" {json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in body.items()]
    FIXTURE.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8", newline="\n")
    print(f"saved {len(body)} responses to {FIXTURE}")
