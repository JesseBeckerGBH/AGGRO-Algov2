"""CLI: every subcommand, exit codes, and clean failure on bad input."""

from __future__ import annotations

from pathlib import Path

import pytest

from research_os import pipeline
from research_os.__main__ import main
from research_os.memory import Memory

ROOT = Path(__file__).resolve().parents[1]
TENNIS = str(ROOT / "missions" / "example-tennis-features.yaml")


class _EmptyConnector:
    name = "empty"

    def search(self, query, *, limit=10):
        return []


def cli(capsys, *argv):
    rc = main(list(argv))
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def run(capsys, db, *extra):
    return cli(capsys, "run", "--mission", TENNIS, "--connector", "fixture",
               "--db", str(db), *extra)


def test_run_prints_brief_and_stats_and_exits_zero(capsys, tmp_path):
    rc, out, err = run(capsys, tmp_path / "m.sqlite", "--no-adapt")
    assert rc == 0
    assert "## Bottom line" in out
    assert "surfaced" in err and "novelty yield" in err


def test_unknown_connector_exits_2_with_a_message_not_a_traceback(capsys, tmp_path):
    rc, _, err = cli(capsys, "run", "--mission", TENNIS, "--connector", "perplexity",
                     "--db", str(tmp_path / "m.sqlite"))
    assert rc == 2 and "unknown connector" in err


def test_missing_or_invalid_mission_file_exits_2(capsys, tmp_path):
    rc, _, err = cli(capsys, "run", "--mission", str(tmp_path / "nope.yaml"),
                     "--db", str(tmp_path / "m.sqlite"))
    assert rc == 2 and "cannot load mission" in err

    bad = tmp_path / "bad.yaml"
    bad.write_text("mission:\n  id: x\n  objective: no success condition\n", encoding="utf-8")
    rc, _, err = cli(capsys, "run", "--mission", str(bad), "--db", str(tmp_path / "m.sqlite"))
    assert rc == 2 and "success_condition" in err


def test_strict_turns_a_silent_empty_run_into_exit_3(capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "get_connectors", lambda spec: [_EmptyConnector()])
    db = tmp_path / "m.sqlite"
    rc, _, _ = run(capsys, db, "--no-adapt")
    assert rc == 0, "default behaviour is unchanged for existing callers"
    rc, _, err = run(capsys, db, "--no-adapt", "--strict")
    assert rc == 3 and "STRICT" in err


def test_strict_passes_when_results_surface(capsys, tmp_path):
    rc, _, _ = run(capsys, tmp_path / "m.sqlite", "--no-adapt", "--strict")
    assert rc == 0


def test_drift_failures_and_vocab_read_back_what_a_run_recorded(capsys, tmp_path):
    db = tmp_path / "m.sqlite"
    run(capsys, db, "--no-adapt")

    rc, out, _ = cli(capsys, "drift", "--mission", TENNIS, "--db", str(db))
    assert rc == 0 and "clean" in out

    rc, out, _ = cli(capsys, "failures", "--mission", TENNIS, "--db", str(db))
    assert rc == 0 and ("coverage_failure" in out or "no failure events" in out)

    rc, out, _ = cli(capsys, "vocab", "--mission", TENNIS, "--db", str(db))
    assert rc == 0
    assert "tennis-abstract point-by-point" in out
    rc, out, _ = cli(capsys, "vocab", "--mission", TENNIS, "--db", str(db),
                     "--promote", "tennis-abstract point-by-point")
    assert "promoted" in out


def test_commands_on_an_empty_database_do_not_crash(capsys, tmp_path):
    db = str(tmp_path / "empty.sqlite")
    for cmd in ("failures", "vocab", "adapt", "drift"):
        rc, _, _ = cli(capsys, cmd, "--mission", TENNIS, "--db", db)
        assert rc in (0, 1), cmd


def test_adaptation_proposal_can_be_approved_then_rolled_back(capsys, tmp_path):
    db = tmp_path / "m.sqlite"
    for _ in range(3):  # stalled coverage/novelty is what triggers a proposal
        run(capsys, db)
    with Memory(db) as mem:
        pending = [r for r in mem.list_policy("example-tennis-features")
                   if r["status"] == "pending_operator"]
    assert pending, "expected a pending_operator proposal after repeated stalled runs"
    ver = str(pending[0]["version"])

    rc, out, _ = cli(capsys, "adapt", "--mission", TENNIS, "--db", str(db), "--approve", ver)
    assert rc == 0 and "active" in out

    rc, out, _ = cli(capsys, "adapt", "--mission", TENNIS, "--db", str(db), "--rollback", ver)
    assert rc == 0 and "rolled_back" in out
