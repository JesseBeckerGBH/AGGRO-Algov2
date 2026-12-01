"""Operations rollup: turn runs.jsonl into a plain-markdown report of how the system actually ran.

    python -m research_os.rollup --out-dir C:\\Users\\Admin\\aggro-nightly --days 14 --write report.md

Everything printed is computed from the run records; nothing is estimated. It reports the bad
numbers (failures, degraded briefs, slow runs) next to the good ones on purpose: a proof pack that
only shows wins is not proof.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path


def load_runs(out_dir: Path, days: float | None = None, now: datetime | None = None) -> list[dict]:
    path = out_dir / "runs.jsonl"
    if not path.exists():
        return []
    now = now or datetime.now(timezone.utc)
    recs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
            ts = datetime.fromisoformat(r["ts"])
        except (ValueError, KeyError):
            continue  # a torn line must not sink the report
        if days is None or ts >= now - timedelta(days=days):
            r["_ts"] = ts
            recs.append(r)
    return sorted(recs, key=lambda r: r["_ts"])


def _pct(n: int, d: int) -> str:
    return f"{(100 * n / d):.0f}%" if d else "n/a"


def _p95(xs: list[float]) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))]


def build_report(recs: list[dict], title: str = "AGGRO operations report") -> str:
    if not recs:
        return f"# {title}\n\nNo runs recorded in this window.\n"
    n = len(recs)
    ok = [r for r in recs if r.get("ok")]
    days = sorted({r["_ts"].date().isoformat() for r in recs})
    durs = [r["duration_s"] for r in recs if "duration_s" in r]
    degraded = [r for r in recs if r.get("llm_degraded")]
    llm_ok = [r for r in recs if r.get("ok") and not r.get("llm_degraded")]
    models = Counter(r["llm_model"] for r in recs if r.get("llm_model"))
    fails: Counter = Counter()
    for r in recs:
        fails.update(r.get("failures") or {})
    drift_bad = [r for r in recs if r.get("drift") not in ("clean", None)]
    briefs = [r for r in recs if r.get("surfaced")]
    retrieve = [r["timing"]["retrieve_s"] for r in recs if r.get("timing")]
    brief_t = [r["timing"]["brief_s"] for r in recs if r.get("timing")]
    pending = sorted({f"{r['mission']} v{v} {lev}" for r in recs for v, lev in r.get("adapt_pending", [])})
    by_mission: dict[str, list[dict]] = {}
    for r in recs:
        by_mission.setdefault(r["mission"], []).append(r)

    L = [f"# {title}", "",
         f"Window: {recs[0]['_ts']:%Y-%m-%d} to {recs[-1]['_ts']:%Y-%m-%d} "
         f"({len(days)} day(s) with runs). Connectors: {', '.join(sorted({r.get('connector', '?') for r in recs}))}.", "",
         "## Headline", "",
         f"- **{n} runs, {len(ok)} completed ({_pct(len(ok), n)})**; {n - len(ok)} failed.",
         f"- **Briefs written by the LLM: {len(llm_ok)} of {n} ({_pct(len(llm_ok), n)});** "
         f"{len(degraded)} fell back to the deterministic brief.",
         f"- Median run {statistics.median(durs):.0f}s, 95th percentile {_p95(durs):.0f}s, slowest {max(durs):.0f}s."
         if durs else "- No duration data.",
         f"- Average per brief: {statistics.mean(r['surfaced'] for r in briefs):.1f} sources surfaced from "
         f"{statistics.mean(r['retrieved'] for r in briefs):.0f} retrieved, "
         f"{statistics.mean(r['domains_in_brief'] for r in briefs if 'domains_in_brief' in r):.1f} distinct domains."
         if briefs and any('domains_in_brief' in r for r in briefs) else "- No brief statistics.",
         f"- Drift breaches: {len(drift_bad)}. Telemetry-classified failures: "
         f"{', '.join(f'{k} x{v}' for k, v in fails.items()) or 'none'}.", ""]
    if retrieve:
        L += ["## Where the time goes", "",
              f"- Retrieval: median {statistics.median(retrieve):.0f}s (Brave is throttled to ~1 request/second).",
              f"- Brief generation: median {statistics.median(brief_t):.0f}s, "
              f"95th percentile {_p95(brief_t):.0f}s, max {max(brief_t):.0f}s.", ""]
    if models:
        L += ["## LLM models that wrote briefs", ""] + [f"- {m}: {c}" for m, c in models.most_common()] + [""]
    L += ["## By mission", "", "| mission | runs | ok | degraded | median s | avg novelty |", "|---|---|---|---|---|---|"]
    for m, rs in sorted(by_mission.items()):
        nov = [r["novelty_yield"] for r in rs if "novelty_yield" in r]
        L.append(f"| {m} | {len(rs)} | {sum(1 for r in rs if r.get('ok'))} | "
                 f"{sum(1 for r in rs if r.get('llm_degraded'))} | "
                 f"{statistics.median(r['duration_s'] for r in rs):.0f} | "
                 f"{(f'{statistics.mean(nov):.0%}' if nov else 'n/a')} |")
    L += ["", "## Needs a human", ""]
    L += [f"- Pending self-annealing proposal (never auto-applied): {p}" for p in pending] or ["- No pending proposals."]
    errs = [r for r in recs if r.get("error")]
    L += [f"- Last error: {errs[-1]['mission']}: {errs[-1]['error']}"] if errs else []
    L += ["", "_Generated from runs.jsonl; every figure above is a count or statistic over those records._", ""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="research_os.rollup", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out-dir", required=True, help="directory holding runs.jsonl")
    p.add_argument("--days", type=float, default=None, help="only runs from the last N days")
    p.add_argument("--write", help="write the markdown here instead of stdout")
    a = p.parse_args(argv)
    report = build_report(load_runs(Path(a.out_dir), a.days))
    if a.write:
        Path(a.write).write_text(report, encoding="utf-8")
        print(f"wrote {a.write}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
