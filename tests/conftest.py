"""Shared test isolation.

No test may touch the repo's real telemetry log or the real SQLite databases.
Before this file existed, the suite appended entries to telemetry/adaptation-log.jsonl
on every run because the log path ignored the db_path the tests passed in.
"""

from __future__ import annotations

import pytest

from research_os.config import repo_root


@pytest.fixture(autouse=True)
def _isolate_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("AGGRO_TELEMETRY_DIR", str(tmp_path / "telemetry"))
    monkeypatch.setenv("AGGRO_MEMORY_DB", str(tmp_path / "api-memory.sqlite"))
    monkeypatch.setenv("AGGRO_JOBS_DB", str(tmp_path / "api-jobs.sqlite"))


@pytest.fixture(scope="session", autouse=True)
def _real_telemetry_untouched():
    """Regression guard: fail the session if anything wrote to the real log."""
    log = repo_root() / "telemetry" / "adaptation-log.jsonl"
    before = log.stat().st_size if log.exists() else None
    yield
    after = log.stat().st_size if log.exists() else None
    assert before == after, "a test modified the real telemetry/adaptation-log.jsonl"
