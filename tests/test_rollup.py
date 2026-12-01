from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from research_os.rollup import build_report, load_runs, main

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _rec(mission="m1", days_ago=0, ok=True, degraded=False, dur=30.0, model="gemini-3.6-flash", **kw):
    r = {"ts": (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds"), "mission": mission,
         "connector": "brave", "ok": ok, "duration_s": dur, "llm_degraded": degraded,
         "retrieved": 80, "surfaced": 6, "domains_in_brief": 4, "novelty_yield": 0.5,
         "failures": {}, "drift": "clean", "adapt_pending": [],
         "timing": {"retrieve_s": 8.0, "brief_s": dur - 8, "total_s": dur, "per_connector": "brave=8.0s"}}
    if model and not degraded:
        r["llm_model"] = model
    r.update(kw)
    return r


def _write(tmp_path, recs):
    (tmp_path / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")


def test_report_counts_are_exact_and_bad_numbers_are_shown(tmp_path):
    recs = [_rec(), _rec(degraded=True, dur=150), _rec(ok=False, error="boom", surfaced=0),
            _rec(model="gemini-3.5-flash-lite")]
    _write(tmp_path, recs)
    rep = build_report(load_runs(tmp_path, now=NOW))
    assert "4 runs, 3 completed (75%)" in rep
    assert "Briefs written by the LLM: 2 of 4 (50%)" in rep
    assert "1 fell back" in rep
    assert "gemini-3.5-flash-lite: 1" in rep
    assert "Last error: m1: boom" in rep


def test_window_filters_old_runs_and_skips_torn_lines(tmp_path):
    _write(tmp_path, [_rec(days_ago=30), _rec(days_ago=1)])
    with open(tmp_path / "runs.jsonl", "a", encoding="utf-8") as f:
        f.write("{torn line\n")
    assert len(load_runs(tmp_path, days=7, now=NOW)) == 1
    assert len(load_runs(tmp_path, days=None, now=NOW)) == 2


def test_pending_proposals_are_listed_as_needing_a_human(tmp_path):
    _write(tmp_path, [_rec(adapt_pending=[["1", "query_family_regeneration"]])])
    rep = build_report(load_runs(tmp_path, now=NOW))
    assert "query_family_regeneration" in rep and "never auto-applied" in rep


def test_empty_window_is_reported_not_crashed(tmp_path):
    assert "No runs recorded" in build_report([])
    assert load_runs(tmp_path) == []


def test_cli_writes_a_file(tmp_path, capsys):
    _write(tmp_path, [_rec(days_ago=0)])
    out = tmp_path / "report.md"
    assert main(["--out-dir", str(tmp_path), "--write", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("# AGGRO operations report")
