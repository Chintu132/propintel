"""The API answers for the four planted stories stay exactly as they were when the fixture was saved."""
import json

from fastapi.testclient import TestClient
import pytest

from app.main import create_app
from scripts.capture_regression import FIXTURE, STORIES, paths

SAVED = json.loads(FIXTURE.read_text(encoding="utf-8")) if FIXTURE.exists() else {}


@pytest.fixture(scope="module")
def client(settings):
    return TestClient(create_app(settings))


def test_the_fixture_covers_every_story_and_the_known_dataset():
    assert list(SAVED) == paths()
    for slug in STORIES:
        assert sum(slug in path for path in SAVED) == 6
    assert {body["dataset"]["fingerprint"] for body in SAVED.values()} == {"ce2591c3e6bb3c1a"}


@pytest.mark.parametrize("path", paths())
def test_story_response_is_unchanged(client, path):
    now = client.get(path).json()
    assert now["evidence_id"] == SAVED[path]["evidence_id"]
    assert now == SAVED[path]
