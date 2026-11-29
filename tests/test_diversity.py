"""Phase 3c: one vendor's own pages must not fill the whole brief, and the
model's inline citations must become links."""

from research_os import rerank
from research_os.briefing import _enforce_class_labels, _link_citations
from research_os.models import Mission, Result

MISSION = Mission(id="m", objective="salesforce pricing changes",
                  success_condition="pricing facts", vocabulary_seed=["salesforce"])


def _r(domain, path, rank, cls="primary", title=None):
    return Result(title=title or f"Salesforce pricing {path} {rank} variant{rank*7}",
                  url=f"https://{domain}/{path}", snippet=f"salesforce pricing update number{rank} detail{rank*13}",
                  raw_rank=rank, domain=domain, source_class=cls)


def _pool():
    rs = [_r("salesforce.com", f"p{i}", i) for i in range(1, 7)]
    rs.append(_r("salesforceben.com", "increase", 7, "aggregator"))
    rs.append(_r("getmonetizely.com", "doomed", 8, "aggregator"))
    for i, d in enumerate(["g2.com", "capterra.com", "reddit.com", "hbr.org"], start=9):
        rs.append(_r(d, f"x{i}", i, "aggregator"))
    return rs


def test_no_domain_exceeds_cap_in_top_six(monkeypatch):
    monkeypatch.delenv("AGGRO_DOMAIN_CAP", raising=False)
    top = rerank.rerank(_pool(), MISSION)[:6]
    counts = {}
    for r in top:
        counts[r.domain] = counts.get(r.domain, 0) + 1
    assert max(counts.values()) <= 2
    assert len(counts) >= 4


def test_cap_can_be_disabled(monkeypatch):
    monkeypatch.setenv("AGGRO_DOMAIN_CAP", "0")
    top = rerank.rerank(_pool(), MISSION)[:6]
    assert all(r.domain == "salesforce.com" for r in top)


def test_overflow_is_kept_not_dropped(monkeypatch):
    monkeypatch.delenv("AGGRO_DOMAIN_CAP", raising=False)
    assert len(rerank.rerank(_pool(), MISSION)) == 12


def test_boilerplate_pages_rank_below_product_pages(monkeypatch):
    monkeypatch.delenv("AGGRO_DOMAIN_CAP", raising=False)
    rs = [_r("salesforce.com", "company/our-story", 1, title="Salesforce our story pricing"),
          _r("salesforce.com", "news/stories/the-history-of-salesforce", 2),
          _r("salesforce.com", "pricing", 3), _r("salesforce.com", "agentforce/pricing", 4)]
    top2 = [r.url for r in rerank.rerank(rs, MISSION)[:2]]
    assert all("pricing" in u and "history" not in u and "our-story" not in u for u in top2)


def test_inline_tags_become_links_in_both_styles():
    urls = {"salesforce.com": "https://salesforce.com/pricing"}
    out = _link_citations("A (salesforce.com, primary) and B (`salesforce.com, primary`), C `salesforce.com, primary`.", urls)
    assert out.count("[salesforce.com](https://salesforce.com/pricing)") == 3
    assert "`" not in out


def test_unknown_domain_tag_left_alone():
    s = "claim (other.com, primary)"
    assert _link_citations(s, {"salesforce.com": "https://x"}) == s


def test_backtick_class_label_is_enforced():
    out = _enforce_class_labels("x (`salesforceben.com, primary`)", {"salesforceben.com": "aggregator"})
    assert "salesforceben.com, aggregator" in out


def test_subdomains_of_one_publisher_share_the_cap(monkeypatch):
    monkeypatch.delenv("AGGRO_DOMAIN_CAP", raising=False)
    rs = [_r("help.miro.com", "a", 1), _r("community.miro.com", "b", 2), _r("miro.com", "c", 3),
          _r("miro.com", "d", 4), _r("g2.com", "e", 5, "aggregator"), _r("capterra.com", "f", 6, "aggregator")]
    top4 = rerank.rerank(rs, MISSION)[:4]
    assert sum(1 for r in top4 if r.domain.endswith("miro.com")) <= 2


def test_root_domain_handles_two_part_tlds():
    assert rerank._root_domain("www.bbc.co.uk") == "bbc.co.uk"
    assert rerank._root_domain("help.miro.com") == "miro.com"
