"""Unattended batch runner: run missions on a cadence and keep a record of every run.

    python -m research_os.runner --missions missions/ci-*.yaml missions/*-vs-*.yaml \\
        --connector brave --brief auto --cycles 2 --out-dir C:\\Users\\Admin\\aggro-soak

Each run is a real `research_os run --strict` subprocess, so what is recorded is exactly
what a scheduler would see. One JSON line per run goes to <out-dir>/runs.jsonl and every
brief is saved under <out-dir>/briefs/. The exit code is 0 only if every run succeeded.
This file is the raw material for the monitoring / proof-of-operation report.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def parse_run_stats(stderr: str) -> dict:
    """Pull the numbers the CLI prints to stderr into a flat dict."""
    s: dict = {}
    m = re.search(r"retrieved (\d+) \(([^)]*)\) -> (\d+) surfaced", stderr)
    if m:
        s["retrieved"], s["per_connector"], s["surfaced"] = int(m[1]), m[2], int(m[3])
    m = re.search(r"domains: (\d+) in briefing / (\d+) in pool", stderr)
    if m:
        s["domains_in_brief"], s["domains_in_pool"] = int(m[1]), int(m[2])
    m = re.search(r"novelty yield: (\d+)%", stderr)
    if m:
        s["novelty_yield"] = int(m[1]) / 100
    m = re.search(r"failures: (.+)", stderr)
    s["failures"] = (
        {k: int(v) for k, v in re.findall(r"(\w+)×(\d+)", m[1])} if m else {}
    )
    if "drift: clean" in stderr:
        s["drift"] = "clean"
    else:
        m = re.search(r"DRIFT: (.+)", stderr)
        s["drift"] = m[1].strip() if m else "unknown"
    m = re.search(r"timing: retrieve ([\d.]+)s \(([^)]*)\) \| brief ([\d.]+)s \| total ([\d.]+)s", stderr)
    if m:
        s["timing"] = {"retrieve_s": float(m[1]), "brief_s": float(m[3]), "total_s": float(m[4]),
                       "per_connector": m[2]}
    m = re.search(r"llm: model=(\S+)", stderr)
    if m:
        s["llm_model"] = m[1]
    m = re.search(r"llm: DEGRADED \((.*)\)", stderr)
    if m:
        s["llm_error"] = m[1]
    s["adapt_pending"] = re.findall(r"adapt PENDING v(\d+): (\w+)", stderr)
    s["llm_degraded"] = False  # set by the caller from the brief body
    return s


def run_one(mission: str, *, connector: str, brief: str, db: Path, out_dir: Path,
            adapt: bool, env: dict) -> dict:
    cmd = [sys.executable, "-m", "research_os", "run", "--mission", mission,
           "--connector", connector, "--brief", brief, "--db", str(db), "--strict"]
    if not adapt:
        cmd.append("--no-adapt")
    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)
    duration = round(time.monotonic() - t0, 2)
    now = datetime.now(timezone.utc)
    rec = {
        "ts": now.isoformat(timespec="seconds"),
        "mission": Path(mission).stem,
        "connector": connector,
        "brief_mode": brief,
        "exit_code": proc.returncode,
        "ok": proc.returncode == 0,
        "duration_s": duration,
        **parse_run_stats(proc.stderr),
    }
    if proc.returncode != 0:
        rec["error"] = (proc.stderr.strip().splitlines() or ["(no stderr)"])[-1][:300]
    if proc.stdout.strip():
        briefs = out_dir / "briefs"
        briefs.mkdir(parents=True, exist_ok=True)
        path = briefs / f"{Path(mission).stem}-{now.strftime('%Y%m%dT%H%M%S%fZ')}.md"
        path.write_text(proc.stdout, encoding="utf-8")
        rec["brief_path"] = str(path)
        rec["brief_sha256"] = hashlib.sha256(proc.stdout.encode("utf-8")).hexdigest()[:16]
        rec["llm_degraded"] = "LLM synthesis was unavailable" in proc.stdout
    return rec


def write_heartbeat(out: Path, recs: list[dict], started: str) -> dict:
    """Atomic status file a monitor can poll: when the last batch finished and how it went."""
    hb = {
        "started": started,
        "finished": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runs": len(recs),
        "failed": sum(1 for r in recs if not r["ok"]),
        "llm_degraded": sum(1 for r in recs if r.get("llm_degraded")),
        "pending_proposals": sorted({f"{r['mission']}:v{v}:{lev}" for r in recs
                                     for v, lev in r.get("adapt_pending", [])}),
        "slowest_s": max((r["duration_s"] for r in recs), default=0),
        "last_error": next((r["error"] for r in reversed(recs) if r.get("error")), None),
    }
    hb["ok"] = hb["failed"] == 0 and hb["runs"] > 0
    tmp = out / "heartbeat.json.tmp"
    tmp.write_text(json.dumps(hb, indent=2), encoding="utf-8")
    os.replace(tmp, out / "heartbeat.json")
    return hb


def check_heartbeat(out: Path, max_age_hours: float) -> tuple[int, str]:
    """0 healthy, 1 stale or last batch failed, 2 no heartbeat at all."""
    path = out / "heartbeat.json"
    if not path.exists():
        return 2, f"no heartbeat at {path}"
    try:
        hb = json.loads(path.read_text(encoding="utf-8"))
        finished = datetime.fromisoformat(hb["finished"])
    except (ValueError, KeyError, OSError) as e:
        return 2, f"unreadable heartbeat: {e}"
    age_h = (datetime.now(timezone.utc) - finished).total_seconds() / 3600
    if age_h > max_age_hours:
        return 1, f"STALE: last batch finished {age_h:.1f}h ago (limit {max_age_hours}h)"
    if not hb.get("ok"):
        return 1, f"FAILING: {hb.get('failed')} of {hb.get('runs')} runs failed: {hb.get('last_error')}"
    return 0, f"OK: {hb['runs']} runs, {age_h:.1f}h ago, slowest {hb['slowest_s']}s"


def _report_failure(message: str) -> None:
    """Optional Sentry hook: only active when SENTRY_DSN is set and sentry_sdk is installed."""
    dsn = os.environ.get("SENTRY_DSN")
    if not dsn:
        return
    try:
        import sentry_sdk  # type: ignore
        sentry_sdk.init(dsn=dsn)
        sentry_sdk.capture_message(message, level="error")
        sentry_sdk.flush(timeout=5)
    except Exception:  # monitoring must never break the run
        pass


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="research_os.runner", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--missions", nargs="+", help="mission YAMLs (globs ok)")
    p.add_argument("--check-heartbeat", action="store_true",
                   help="monitor mode: exit 0/1/2 from <out-dir>/heartbeat.json, run nothing")
    p.add_argument("--max-age-hours", type=float, default=26.0)
    p.add_argument("--connector", default="brave")
    p.add_argument("--brief", choices=("render", "llm", "auto"), default="auto")
    p.add_argument("--cycles", type=int, default=1)
    p.add_argument("--out-dir", required=True, help="records, briefs, memory db, telemetry")
    p.add_argument("--no-adapt", action="store_true")
    args = p.parse_args(argv)

    if args.check_heartbeat:
        code, msg = check_heartbeat(Path(args.out_dir), args.max_age_hours)
        print(msg)
        return code
    if not args.missions:
        p.error("--missions is required unless --check-heartbeat")

    missions: list[str] = []
    for pat in args.missions:
        missions += sorted(glob.glob(pat)) or [pat]
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, AGGRO_TELEMETRY_DIR=str(out / "telemetry"),
               PYTHONIOENCODING="utf-8")
    db = out / "memory.sqlite"

    failed = 0
    recs: list[dict] = []
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with open(out / "runs.jsonl", "a", encoding="utf-8") as log:
        for cycle in range(1, args.cycles + 1):
            for m in missions:
                rec = run_one(m, connector=args.connector, brief=args.brief, db=db,
                              out_dir=out, adapt=not args.no_adapt, env=env)
                rec["cycle"] = cycle
                recs.append(rec)
                log.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log.flush()
                failed += 0 if rec["ok"] else 1
                print(f"[cycle {cycle}] {rec['mission']:<32} exit={rec['exit_code']} "
                      f"retrieved={rec.get('retrieved', '-')} surfaced={rec.get('surfaced', '-')} "
                      f"{rec['duration_s']}s" + (" LLM-DEGRADED" if rec["llm_degraded"] else ""))
    hb = write_heartbeat(out, recs, started)
    print(f"\n{len(missions) * args.cycles - failed} ok, {failed} failed -> {out / 'runs.jsonl'}")
    if hb["pending_proposals"]:
        print("pending proposals (never auto-applied): " + ", ".join(hb["pending_proposals"]))
    if failed:
        _report_failure(f"AGGRO batch: {failed} of {len(recs)} runs failed: {hb['last_error']}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
