"""Fault injection: dead or misbehaving connectors must degrade the run, never kill it,
and never be mistaken for success."""

from __future__ import annotations

from pathlib import Path

from research_os import adaptation, pipeline
from research_os.models import Result
from research_os.pipeline import load_mission, run_mission

ROOT = Path(__file__).resolve().parents[1]
MISSION = ROOT / "missions" / "example-tennis-features.yaml"


class _Dead:
    name = "dead"

    def search(self, query, *, limit=10):
        raise TimeoutError("synthetic timeout")


class _Good:
    name = "good"

    def search(self, query, *, limit=10):
        return [Result(
            title="Surface-adjusted return games won predicts tennis match outcome",
            url="https://arxiv.org/abs/2401.10101",
            snippet="return games won and serve plus one predict tennis match outcome",
            connector=self.name, raw_rank=1,
        )]


def _classes(out):
    return {f["failure_class"] for f in out.failures}


def test_all_connectors_dead_still_completes_and_is_classified_as_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "get_connectors", lambda spec: [_Dead()])
    out = run_mission(load_mission(MISSION), db_path=tmp_path / "m.sqlite", adapt=False)
    assert out.retrieved == 0 and out.briefing.surfaced == 0
    assert "connector_failure" in _classes(out)
    assert "Nothing material surfaced" in out.briefing.body


def test_one_dead_connector_does_not_block_the_healthy_one(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "get_connectors", lambda spec: [_Dead(), _Good()])
    out = run_mission(load_mission(MISSION), db_path=tmp_path / "m.sqlite", adapt=False)
    assert out.retrieved > 0 and out.briefing.surfaced > 0
    assert "connector_failure" in _classes(out)
    assert any("dead" in f["detail"] for f in out.failures if f["failure_class"] == "connector_failure")


def test_adaptation_log_goes_to_the_override_dir_not_the_repo(tmp_path, monkeypatch):
    target = tmp_path / "custom-telemetry"
    monkeypatch.setenv("AGGRO_TELEMETRY_DIR", str(target))
    assert adaptation._log_path() == target / "adaptation-log.jsonl"
    assert target.is_dir()
