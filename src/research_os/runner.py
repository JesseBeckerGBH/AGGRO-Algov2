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


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="research_os.runner", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--missions", nargs="+", required=True, help="mission YAMLs (globs ok)")
    p.add_argument("--connector", default="brave")
    p.add_argument("--brief", choices=("render", "llm", "auto"), default="auto")
    p.add_argument("--cycles", type=int, default=1)
    p.add_argument("--out-dir", required=True, help="records, briefs, memory db, telemetry")
    p.add_argument("--no-adapt", action="store_true")
    args = p.parse_args(argv)

    missions: list[str] = []
    for pat in args.missions:
        missions += sorted(glob.glob(pat)) or [pat]
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, AGGRO_TELEMETRY_DIR=str(out / "telemetry"),
               PYTHONIOENCODING="utf-8")
    db = out / "memory.sqlite"

    failed = 0
    with open(out / "runs.jsonl", "a", encoding="utf-8") as log:
        for cycle in range(1, args.cycles + 1):
            for m in missions:
                rec = run_one(m, connector=args.connector, brief=args.brief, db=db,
                              out_dir=out, adapt=not args.no_adapt, env=env)
                rec["cycle"] = cycle
                log.write(json.dumps(rec, ensure_ascii=False) + "\n")
                log.flush()
                failed += 0 if rec["ok"] else 1
                print(f"[cycle {cycle}] {rec['mission']:<32} exit={rec['exit_code']} "
                      f"retrieved={rec.get('retrieved', '-')} surfaced={rec.get('surfaced', '-')} "
                      f"{rec['duration_s']}s" + (" LLM-DEGRADED" if rec["llm_degraded"] else ""))
    print(f"\n{len(missions) * args.cycles - failed} ok, {failed} failed -> {out / 'runs.jsonl'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
