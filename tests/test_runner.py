"""Batch runner: stats parsing and a full offline batch through real subprocesses."""

from __future__ import annotations

import json
from pathlib import Path

from research_os.runner import main, parse_run_stats

ROOT = Path(__file__).resolve().parents[1]

SAMPLE = """\
[ci-x] retrieved 80 (brave=80) -> 6 surfaced
  domains: 5 in briefing / 8 in pool  |  top-domain share (memory): 22%
  novelty yield: 45%
  failures: coverage_failure×2, novelty_failure×1
  DRIFT: novelty_yield (0% < floor 20%); primary_share (0% < floor 30%)
  adapt PENDING v3: query_family_regeneration — regenerate the query family
"""


def test_parse_run_stats_extracts_every_field():
    s = parse_run_stats(SAMPLE)
    assert (s["retrieved"], s["surfaced"], s["per_connector"]) == (80, 6, "brave=80")
    assert (s["domains_in_brief"], s["domains_in_pool"]) == (5, 8)
    assert s["novelty_yield"] == 0.45
    assert s["failures"] == {"coverage_failure": 2, "novelty_failure": 1}
    assert s["drift"].startswith("novelty_yield")
    assert s["adapt_pending"] == [("3", "query_family_regeneration")]


def test_parse_run_stats_handles_clean_and_empty_output():
    assert parse_run_stats("  drift: clean\n")["drift"] == "clean"
    empty = parse_run_stats("")
    assert empty["failures"] == {} and empty["drift"] == "unknown" and "retrieved" not in empty


def test_offline_batch_writes_one_record_and_one_brief_per_run(tmp_path, monkeypatch):
    monkeypatch.setenv("AGGRO_FIXTURE_CORPUS", str(ROOT / "tests/fixtures/ci/mural-vs-miro.json"))
    out = tmp_path / "soak"
    rc = main(["--missions", str(ROOT / "missions/mural-vs-miro.yaml"),
               str(ROOT / "missions/ci-ramp-vs-brex.yaml"),
               "--connector", "fixture", "--brief", "render", "--cycles", "2",
               "--out-dir", str(out), "--no-adapt"])
    assert rc == 0
    recs = [json.loads(ln) for ln in (out / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(recs) == 4 and all(r["ok"] and r["exit_code"] == 0 for r in recs)
    assert all(r["surfaced"] > 0 and Path(r["brief_path"]).exists() for r in recs)
    assert {r["cycle"] for r in recs} == {1, 2}
    assert len(list((out / "briefs").glob("*.md"))) == 4


def test_batch_exits_nonzero_and_records_the_error_when_a_run_fails(tmp_path):
    out = tmp_path / "soak"
    rc = main(["--missions", str(tmp_path / "missing.yaml"), "--connector", "fixture",
               "--out-dir", str(out)])
    rec = json.loads((out / "runs.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rc == 1 and rec["ok"] is False and rec["exit_code"] == 2
    assert "cannot load mission" in rec["error"]
