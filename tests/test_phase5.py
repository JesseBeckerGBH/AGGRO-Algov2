"""Phase 5: stage timing, heartbeat, staleness check, and the proposal policy."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from research_os import adaptation
from research_os.runner import check_heartbeat, main, parse_run_stats

ROOT = Path(__file__).resolve().parents[1]


def _batch(tmp_path, monkeypatch, extra=()):
    monkeypatch.setenv("AGGRO_FIXTURE_CORPUS", str(ROOT / "tests/fixtures/ci/mural-vs-miro.json"))
    out = tmp_path / "soak"
    rc = main(["--missions", str(ROOT / "missions/mural-vs-miro.yaml"), "--connector", "fixture",
               "--brief", "render", "--out-dir", str(out), "--no-adapt", *extra])
    return rc, out


def test_run_records_stage_timing(tmp_path, monkeypatch):
    rc, out = _batch(tmp_path, monkeypatch)
    rec = json.loads((out / "runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
    t = rec["timing"]
    assert rc == 0 and t["total_s"] >= t["retrieve_s"] >= 0 and "fixture=" in t["per_connector"]


def test_parse_timing_line():
    s = parse_run_stats("  timing: retrieve 12.5s (brave=12.4s) | brief 8.1s | total 25.0s\n")
    assert s["timing"] == {"retrieve_s": 12.5, "brief_s": 8.1, "total_s": 25.0,
                           "per_connector": "brave=12.4s"}


def test_heartbeat_written_after_batch_and_reads_healthy(tmp_path, monkeypatch):
    rc, out = _batch(tmp_path, monkeypatch)
    hb = json.loads((out / "heartbeat.json").read_text(encoding="utf-8"))
    assert hb["ok"] is True and hb["runs"] == 1 and hb["failed"] == 0
    assert check_heartbeat(out, 26)[0] == 0
    assert not (out / "heartbeat.json.tmp").exists()


def test_heartbeat_reports_failure(tmp_path):
    out = tmp_path / "soak"
    main(["--missions", str(tmp_path / "missing.yaml"), "--connector", "fixture", "--out-dir", str(out)])
    code, msg = check_heartbeat(out, 26)
    assert code == 1 and "FAILING" in msg


def test_stale_heartbeat_is_flagged(tmp_path, monkeypatch):
    _, out = _batch(tmp_path, monkeypatch)
    p = out / "heartbeat.json"
    hb = json.loads(p.read_text(encoding="utf-8"))
    hb["finished"] = (datetime.now(timezone.utc) - timedelta(hours=40)).isoformat(timespec="seconds")
    p.write_text(json.dumps(hb), encoding="utf-8")
    code, msg = check_heartbeat(out, 26)
    assert code == 1 and "STALE" in msg


def test_missing_or_corrupt_heartbeat_is_exit_2(tmp_path):
    assert check_heartbeat(tmp_path, 26)[0] == 2
    (tmp_path / "heartbeat.json").write_text("{not json", encoding="utf-8")
    assert check_heartbeat(tmp_path, 26)[0] == 2


def test_check_heartbeat_cli_runs_nothing_and_returns_code(tmp_path, monkeypatch, capsys):
    _, out = _batch(tmp_path, monkeypatch)
    n_before = len((out / "runs.jsonl").read_text(encoding="utf-8").splitlines())
    assert main(["--check-heartbeat", "--out-dir", str(out)]) == 0
    assert len((out / "runs.jsonl").read_text(encoding="utf-8").splitlines()) == n_before
    assert "OK" in capsys.readouterr().out


def test_only_low_risk_levers_may_auto_apply():
    """Ranking-affecting changes must wait for a human. Widening this set is a policy change."""
    assert adaptation._AUTO_LEVERS == {"connector_routing", "briefing_length_target"}
