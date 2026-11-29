"""Brave connector against mocked HTTP: parsing, retry policy, failure modes."""

from __future__ import annotations

import json
import urllib.error

import pytest

from research_os.connectors import brave
from research_os.connectors.brave import BraveConnector


class _Resp:
    def __init__(self, payload):
        self._b = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, None)


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr(brave, "load_dotenv", lambda *a, **k: None)  # ignore the real .env
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "test-key")
    monkeypatch.setattr(brave.time, "sleep", lambda s: None)
    return BraveConnector(max_retries=3, backoff=1.0)


def _serve(monkeypatch, *outcomes):
    """Each call to urlopen consumes one outcome: a payload or an exception."""
    seen = []

    def fake(req, timeout=None):
        seen.append(req)
        o = outcomes[min(len(seen), len(outcomes)) - 1]
        if isinstance(o, Exception):
            raise o
        return _Resp(o)

    monkeypatch.setattr(brave.urllib.request, "urlopen", fake)
    return seen


def test_parses_results_in_rank_order_and_sends_auth_header(conn, monkeypatch):
    seen = _serve(monkeypatch, {"web": {"results": [
        {"title": "  A  ", "url": " https://a.example/x ", "description": " one "},
        {"title": "B", "url": "https://b.example/y"},
    ]}})
    out = conn.search("q", limit=5)
    assert [r.raw_rank for r in out] == [1, 2]
    assert out[0].title == "A" and out[0].url == "https://a.example/x" and out[0].snippet == "one"
    assert out[1].snippet == ""
    assert all(r.connector == "brave" for r in out)
    assert seen[0].headers["X-subscription-token"] == "test-key"


def test_count_is_clamped_to_brave_limits(conn, monkeypatch):
    seen = _serve(monkeypatch, {"web": {"results": []}})
    conn.search("q", limit=500)
    assert "count=20" in seen[0].full_url
    conn.search("q", limit=0)
    assert "count=1" in seen[1].full_url


def test_missing_key_fails_loudly_without_calling_the_network(monkeypatch):
    monkeypatch.setattr(brave, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)
    seen = _serve(monkeypatch, {"web": {"results": []}})
    with pytest.raises(RuntimeError, match="BRAVE_SEARCH_API_KEY"):
        BraveConnector().search("q")
    assert seen == []


def test_retries_429_then_succeeds(conn, monkeypatch):
    seen = _serve(monkeypatch, _http_error(429),
                  {"web": {"results": [{"title": "t", "url": "https://a.example"}]}})
    assert len(conn.search("q")) == 1
    assert len(seen) == 2


def test_gives_up_after_max_retries_on_persistent_500(conn, monkeypatch):
    seen = _serve(monkeypatch, _http_error(500))
    with pytest.raises(urllib.error.HTTPError):
        conn.search("q")
    assert len(seen) == 3


def test_auth_errors_are_not_retried(conn, monkeypatch):
    seen = _serve(monkeypatch, _http_error(401))
    with pytest.raises(urllib.error.HTTPError):
        conn.search("q")
    assert len(seen) == 1


def test_network_errors_are_retried_then_raised(conn, monkeypatch):
    seen = _serve(monkeypatch, urllib.error.URLError("dns down"))
    with pytest.raises(urllib.error.URLError):
        conn.search("q")
    assert len(seen) == 3


@pytest.mark.parametrize("payload", [{}, {"web": None}, {"web": {}}, {"web": {"results": None}}])
def test_missing_or_null_result_sections_yield_empty_list(conn, monkeypatch, payload):
    _serve(monkeypatch, payload)
    assert conn.search("q") == []


def test_malformed_json_raises_instead_of_returning_garbage(conn, monkeypatch):
    _serve(monkeypatch, b"<html>not json</html>")
    with pytest.raises(ValueError):
        conn.search("q")


def test_null_fields_do_not_crash_and_urlless_items_are_dropped(conn, monkeypatch):
    _serve(monkeypatch, {"web": {"results": [
        {"title": None, "url": "https://a.example", "description": None},
        {"title": "no url", "url": None},
        {"title": "empty url", "url": "  "},
    ]}})
    out = conn.search("q")
    assert len(out) == 1
    assert out[0].title == "" and out[0].snippet == ""
