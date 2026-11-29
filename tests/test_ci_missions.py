"""Competitive-intelligence missions, end to end and offline.

Runs each CI mission against its synthetic corpus (tests/fixtures/ci/*.json, every record
tagged [FIXTURE]) and asserts the product promises a buyer is told about:
sources are traceable, class beats relevance, duplicates collapse, markup is stripped,
vendor marketing about a competitor is not first-party evidence, and the brief does not
contradict itself.

Regenerate the golden briefs deliberately (and review the diff):
    $env:UPDATE_GOLDEN="1"; pytest tests/test_ci_missions.py; Remove-Item Env:UPDATE_GOLDEN
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from research_os.__main__ import main
from research_os.canonical import canonical_url
from research_os.classify import classify_one
from research_os.models import Result
from research_os.pipeline import load_mission, run_mission
from research_os.rerank import _class_rank

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "ci"
GOLDEN = ROOT / "tests" / "golden"

# fixture name -> (mission file, strength of the contradiction the corpus plants)
CASES = {
    "hubspot-vs-salesforce": ("hubspot-vs-salesforce.yaml", "strong"),
    "dropbox-vs-google-workspace": ("dropbox-vs-google-workspace.yaml", "strong"),
    "klaviyo-vs-mailchimp": ("klaviyo-vs-mailchimp.yaml", "weak"),
    "mural-vs-miro": ("mural-vs-miro.yaml", "weak"),
    "ramp-vs-brex": ("ci-ramp-vs-brex.yaml", "none"),
}


def corpus(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def url_of(name: str, role: str) -> str:
    return next(i["url"] for i in corpus(name) if i["_role"] == role)


def section(body: str, title: str) -> str:
    m = re.search(rf"## {re.escape(title)}\n(.*?)(?=\n## |\Z)", body, re.S)
    return m.group(1) if m else ""


def _run(name, tmp_path, monkeypatch, db=None, adapt=False):
    monkeypatch.setenv("AGGRO_FIXTURE_CORPUS", str(FIXTURES / f"{name}.json"))
    mission = load_mission(ROOT / "missions" / CASES[name][0])
    return run_mission(mission, connector="fixture", db_path=db or tmp_path / "m.sqlite",
                       adapt=adapt)


@pytest.fixture(params=list(CASES))
def case(request, tmp_path, monkeypatch):
    name = request.param
    return name, CASES[name][1], _run(name, tmp_path, monkeypatch)


def test_offline_run_surfaces_a_brief_led_by_a_strong_source(case):
    _, _, out = case
    assert out.briefing.surfaced >= 4
    assert out.reranked[0].source_class in {"primary", "high_trust_secondary"}


def test_class_buckets_never_interleave(case):
    _, _, out = case
    # the per-domain cap deliberately moves a publisher's extra pages behind
    # other domains; the strict class order holds for everything within its cap
    within = [r for r in out.reranked if not any("domain_cap" in n for n in r.rerank_notes)]
    ranks = [_class_rank(r.source_class) for r in within]
    assert ranks == sorted(ranks), "a lower class outranked a higher one"


def test_every_brief_item_links_its_source(case):
    _, _, out = case
    items = [ln for ln in out.briefing.body.splitlines() if ln.startswith("- **")]
    assert items
    assert all(re.search(r"https?://", ln) for ln in items)


def test_tracking_param_duplicate_collapses_to_one_source(case):
    name, _, out = case
    dup = canonical_url(url_of(name, "first_party_pricing_dup"))
    assert dup == canonical_url(url_of(name, "first_party_pricing"))
    assert sum(1 for r in out.reranked if r.canonical_url == dup) == 1


def test_syndicated_copy_is_never_presented_as_new(case):
    _, _, out = case
    new = section(out.briefing.body, "What is new")
    assert "apnews.com" not in new


def test_markup_is_stripped_from_titles_and_snippets(case):
    _, _, out = case
    body = out.briefing.body
    assert "<b>" not in body and "&amp;" not in body and "<br>" not in body


def test_off_topic_primary_source_is_dropped(case):
    name, _, out = case
    off = canonical_url(url_of(name, "offtopic_primary"))
    assert all(r.canonical_url != off for r in out.reranked)


def test_vendor_comparison_page_is_not_first_party_evidence(case):
    name, _, out = case
    url = canonical_url(url_of(name, "vendor_comparison_page"))
    row = next(r for r in out.reranked if r.canonical_url == url)
    assert (row.source_class, row.class_signal) == ("aggregator", "vendor_comparison_page")


def test_first_party_pricing_page_is_primary(case):
    name, _, out = case
    url = canonical_url(url_of(name, "first_party_pricing"))
    row = next(r for r in out.reranked if r.canonical_url == url)
    assert row.source_class == "primary"


def test_contradiction_section_reflects_how_strong_the_evidence_is(case):
    _, strength, out = case
    contra = section(out.briefing.body, "What contradicts it")
    if strength == "strong":
        assert "(primary)" in contra or "(high_trust_secondary)" in contra
        assert "unverified signal" not in contra
    elif strength == "weak":
        assert "unverified signal" in contra
    else:
        assert "No disconfirming evidence surfaced." in contra


def test_confidence_never_contradicts_the_contradictions_section(case):
    _, strength, out = case
    confidence = section(out.briefing.body, "Confidence")
    if strength == "strong":
        assert "no primary-source contradiction retrieved yet" not in confidence
        assert "listed under contradictions" in confidence
    else:
        assert "listed under contradictions" not in confidence


def test_second_run_finds_nothing_new(tmp_path, monkeypatch, case):
    name, _, _ = case
    db = tmp_path / "again.sqlite"
    _run(name, tmp_path, monkeypatch, db=db)
    second = _run(name, tmp_path, monkeypatch, db=db)
    assert "Nothing here is new" in section(second.briefing.body, "What is new")


def test_brief_matches_golden(case):
    name, _, out = case
    body = out.briefing.body.replace("\r\n", "\n").strip() + "\n"
    path = GOLDEN / f"ci_{name}.md"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        path.write_text(body, encoding="utf-8", newline="\n")
    assert path.exists(), "no golden file; run once with UPDATE_GOLDEN=1 and review it"
    assert body == path.read_text(encoding="utf-8").replace("\r\n", "\n"), (
        "Brief output changed. If intentional, regenerate with UPDATE_GOLDEN=1 "
        "and review the diff; never edit a golden file just to go green."
    )


@pytest.mark.parametrize("name", list(CASES))
def test_scheduler_style_strict_run_succeeds_offline(name, capsys, tmp_path, monkeypatch):
    monkeypatch.setenv("AGGRO_FIXTURE_CORPUS", str(FIXTURES / f"{name}.json"))
    rc = main(["run", "--mission", str(ROOT / "missions" / CASES[name][0]),
               "--connector", "fixture", "--db", str(tmp_path / "m.sqlite"),
               "--no-adapt", "--strict"])
    assert rc == 0
    assert "[FIXTURE]" in capsys.readouterr().out


@pytest.mark.parametrize("url", [
    "https://www.hubspot.com/compare/hubspot-vs-salesforce",
    "https://www.mural.co/comparison/mural-vs-miro",
    "https://example.com/alternatives/x",
])
def test_comparison_paths_are_demoted_for_first_party_domains(url):
    mission = load_mission(ROOT / "missions" / "hubspot-vs-salesforce.yaml")
    cls, sig = classify_one(Result(title="t", url=url, domain=url.split("/")[2]), mission)
    assert cls == "aggregator"


def test_ordinary_first_party_pages_are_still_primary():
    mission = load_mission(ROOT / "missions" / "hubspot-vs-salesforce.yaml")
    r = Result(title="t", url="https://www.hubspot.com/pricing/sales", domain="www.hubspot.com")
    assert classify_one(r, mission) == ("primary", "first_party_domain")
