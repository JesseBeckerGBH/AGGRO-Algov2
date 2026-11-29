"""FastAPI layer: every route, the job lifecycle, and the failure paths."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from research_os.pipeline import load_mission

ROOT = Path(__file__).resolve().parents[1]
TENNIS = load_mission(ROOT / "missions" / "example-tennis-features.yaml")


def payload(**over) -> dict:
    base = {
        "id": "t-api-1",
        "objective": TENNIS.objective,
        "success_condition": TENNIS.success_condition,
        "vocabulary_seed": TENNIS.vocabulary_seed,
        "connector": "fixture",
    }
    base.update(over)
    return base


@pytest.fixture
def client():
    from src.api.main import app

    with TestClient(app) as c:
        yield c


def test_health_reports_both_databases(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["memory_db"] == "ok" and body["jobs_db"] == "ok"


def test_health_degrades_with_503_when_a_database_cannot_open(client, monkeypatch, tmp_path):
    # a directory cannot be opened as a SQLite file
    monkeypatch.setenv("AGGRO_MEMORY_DB", str(tmp_path))
    r = client.get("/api/health")
    assert r.status_code == 503
    assert r.json()["status"] == "degraded"
    assert r.json()["memory_db"].startswith("error")


def test_lists_start_empty_and_trailing_slash_is_optional(client):
    assert client.get("/api/missions/").json() == []
    assert client.get("/api/missions").status_code == 200  # redirects, then works
    assert client.get("/api/briefs/").json() == []


def test_mission_run_goes_queued_to_done_and_exposes_brief(client):
    r = client.post("/api/missions/", json=payload())
    assert r.status_code == 202
    assert r.json()["status"] == "queued"

    jobs = client.get("/api/missions/t-api-1/jobs").json()
    assert len(jobs) == 1
    assert jobs[0]["status"] == "done", jobs[0]
    assert jobs[0]["started_at"] and jobs[0]["finished_at"]

    mission = client.get("/api/missions/t-api-1").json()
    assert mission["latest_job"]["status"] == "done"

    briefs = client.get("/api/briefs/", params={"mission_id": "t-api-1"}).json()
    assert len(briefs) == 1 and briefs[0]["surfaced"] > 0
    bid = briefs[0]["briefing_id"]

    detail = client.get(f"/api/briefs/{bid}").json()
    assert "## Bottom line" in detail["body"]
    assert detail["evidence"], "brief detail must carry evidence records"

    results = client.get("/api/missions/t-api-1/results").json()
    assert results and all(r["url"] for r in results)

    md = client.get(f"/api/briefs/{bid}/export")
    assert md.status_code == 200 and md.text.startswith("# Intelligence Brief")
    raw = client.get(f"/api/briefs/{bid}/export", params={"fmt": "txt"})
    assert raw.text.startswith("## Bottom line")


def test_rerunning_the_same_mission_adds_a_job_and_a_brief_not_a_duplicate_mission(client):
    for _ in range(2):
        assert client.post("/api/missions/", json=payload()).status_code == 202
    assert len(client.get("/api/missions/").json()) == 1
    assert len(client.get("/api/missions/t-api-1/jobs").json()) == 2
    assert len(client.get("/api/briefs/", params={"mission_id": "t-api-1"}).json()) == 2


def test_unknown_ids_return_404(client):
    assert client.get("/api/missions/nope").status_code == 404
    assert client.get("/api/missions/nope/results").status_code == 404
    assert client.get("/api/briefs/9999").status_code == 404
    assert client.get("/api/briefs/9999/export").status_code == 404


@pytest.mark.parametrize("bad", [
    {"objective": "x"},                                   # success_condition missing
    payload(connector="perplexity"),                      # not a real connector
    payload(novelty_requirement="extreme"),               # not low|medium|high
])
def test_invalid_requests_are_rejected_and_nothing_is_queued(client, bad):
    assert client.post("/api/missions/", json=bad).status_code == 422
    assert client.get("/api/missions/t-api-1/jobs").json() == []


def test_engine_crash_is_recorded_as_failed_job_with_the_error(client, monkeypatch):
    import src.api.routers.missions as missions_router

    def boom(*a, **k):
        raise RuntimeError("synthetic engine failure")

    monkeypatch.setattr(missions_router, "run_mission", boom)
    assert client.post("/api/missions/", json=payload()).status_code == 202
    job = client.get("/api/missions/t-api-1/jobs").json()[0]
    assert job["status"] == "failed"
    assert "synthetic engine failure" in job["error"]
    assert job["finished_at"]
