"""Unattended-run resilience: overlapping runs, a bad database, a failing LLM, rate limits."""

from __future__ import annotations

import sqlite3
import threading
import urllib.error
from pathlib import Path

import pytest

from research_os import briefing as briefing_mod
from research_os import llm, pipeline
from research_os.__main__ import main
from research_os.connectors import brave
from research_os.connectors.brave import BraveConnector
from research_os.memory import Memory
from research_os.pipeline import load_mission, run_mission

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "ci"
MISSIONS = ["hubspot-vs-salesforce", "dropbox-vs-google-workspace", "klaviyo-vs-mailchimp",
            "mural-vs-miro", "ci-ramp-vs-brex"]


def _concurrent(db, names):
    errors, ok = [], []

    def work(n):
        try:
            out = run_mission(load_mission(ROOT / "missions" / f"{n}.yaml"),
                              connector="fixture", db_path=db, adapt=True)
            ok.append(out.briefing.surfaced)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{n}: {type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=work, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return ok, errors


def test_overlapping_runs_of_the_same_mission_all_succeed(tmp_path, monkeypatch):
    monkeypatch.setenv("AGGRO_FIXTURE_CORPUS", str(FIX / "mural-vs-miro.json"))
    db = tmp_path / "shared.sqlite"
    ok, errors = _concurrent(db, ["mural-vs-miro"] * 8)
    assert not errors, errors
    assert len(ok) == 8
    with Memory(db) as mem:
        assert len(mem.list_missions()) == 1
        assert len(mem.list_briefings(mission_id="ci-mural-vs-miro")) == 8


def test_overlapping_runs_of_different_missions_share_one_database(tmp_path, monkeypatch):
    monkeypatch.setenv("AGGRO_FIXTURE_CORPUS", str(FIX / "mural-vs-miro.json"))
    ok, errors = _concurrent(tmp_path / "shared.sqlite", MISSIONS * 2)
    assert not errors, errors
    assert len(ok) == 10


def test_memory_uses_wal_and_waits_for_locks(tmp_path):
    with Memory(tmp_path / "m.sqlite") as mem:
        assert mem.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert mem.conn.execute("PRAGMA busy_timeout").fetchone()[0] >= 30000


def test_corrupt_memory_file_exits_4_with_a_message(capsys, tmp_path):
    bad = tmp_path / "bad.sqlite"
    bad.write_bytes(b"this is not a sqlite database" * 50)
    rc = main(["run", "--mission", str(ROOT / "missions" / "example-tennis-features.yaml"),
               "--connector", "fixture", "--db", str(bad)])
    err = capsys.readouterr().err
    assert rc == 4 and "memory database problem" in err


def _llm_always_fails(*a, **k):
    raise llm.LLMError("synthetic provider outage")


def test_auto_brief_degrades_to_deterministic_when_the_llm_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "available_provider", lambda: "gemini")
    monkeypatch.setattr(briefing_mod, "synthesize", _llm_always_fails)
    out = run_mission(load_mission(ROOT / "missions" / "example-tennis-features.yaml"),
                      connector="fixture", db_path=tmp_path / "m.sqlite", brief_mode="auto")
    assert out.briefing.surfaced > 0
    assert "## Bottom line" in out.briefing.body
    assert "LLM synthesis was unavailable" in out.briefing.body


def test_explicit_llm_brief_still_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setattr(briefing_mod, "synthesize", _llm_always_fails)
    with pytest.raises(llm.LLMError):
        run_mission(load_mission(ROOT / "missions" / "example-tennis-features.yaml"),
                    connector="fixture", db_path=tmp_path / "m.sqlite", brief_mode="llm")


def test_brave_requests_are_spaced_to_the_configured_interval(monkeypatch):
    monkeypatch.setattr(brave, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "k")
    monkeypatch.setattr(brave.time, "monotonic", lambda: 100.0)  # frozen clock
    sleeps = []
    monkeypatch.setattr(brave.time, "sleep", sleeps.append)

    class _R:
        def read(self):
            return b'{"web": {"results": []}}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(brave.urllib.request, "urlopen", lambda req, timeout=None: _R())
    c = BraveConnector(min_interval=1.05)
    for _ in range(3):
        c.search("q")
    assert sleeps == [1.05, 1.05]  # first request is immediate, the next two wait


def test_brave_throttle_can_be_disabled(monkeypatch):
    monkeypatch.setattr(brave, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "k")
    monkeypatch.setenv("BRAVE_MIN_INTERVAL", "0")
    sleeps = []
    monkeypatch.setattr(brave.time, "sleep", sleeps.append)

    class _R:
        def read(self):
            return b'{"web": {"results": []}}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(brave.urllib.request, "urlopen", lambda req, timeout=None: _R())
    c = BraveConnector()
    c.search("q")
    c.search("q")
    assert sleeps == []


def test_a_rate_limited_connector_degrades_the_run_instead_of_killing_it(tmp_path, monkeypatch):
    class _Limited:
        name = "brave"

        def search(self, query, *, limit=10):
            raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None)

    monkeypatch.setattr(pipeline, "get_connectors", lambda spec: [_Limited()])
    out = run_mission(load_mission(ROOT / "missions" / "example-tennis-features.yaml"),
                      db_path=tmp_path / "m.sqlite", adapt=False)
    assert out.retrieved == 0
    assert any(f["failure_class"] == "connector_failure" and "HTTPError" in f["detail"]
               or "429" in f["detail"] for f in out.failures)


def test_degraded_run_records_why(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "available_provider", lambda: "gemini")
    monkeypatch.setattr(briefing_mod, "synthesize", _llm_always_fails)
    out = run_mission(load_mission(ROOT / "missions" / "example-tennis-features.yaml"),
                      connector="fixture", db_path=tmp_path / "m.sqlite", brief_mode="auto")
    assert "synthetic provider outage" in out.llm_error


def test_llm_timeout_is_configurable_and_has_a_floor(monkeypatch):
    monkeypatch.delenv("LLM_TIMEOUT", raising=False)
    assert llm._timeout() == 90.0
    monkeypatch.setenv("LLM_TIMEOUT", "150")
    assert llm._timeout() == 150.0
    monkeypatch.setenv("LLM_TIMEOUT", "1")
    assert llm._timeout() == 5.0
    monkeypatch.setenv("LLM_TIMEOUT", "junk")
    assert llm._timeout() == 90.0