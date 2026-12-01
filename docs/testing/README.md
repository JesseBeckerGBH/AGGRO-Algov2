# Testing and running AGGRO-Algov2

## Run the tests

```powershell
cd C:\Users\Admin\projects\AGGRO-Algov2
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"   # once
.\.venv\Scripts\python.exe -m pytest -q
```

Tests are fully isolated: `tests/conftest.py` redirects the telemetry log and the API
databases to a temp dir, and a session guard fails the run if anything touches the real
`telemetry/adaptation-log.jsonl`.

| File | Covers |
|---|---|
| `test_pipeline`, `test_rerank`, `test_canonical`, `test_classify`, `test_novelty`, `test_memory`, `test_briefing`, `test_promises` | Engine stages, golden brief, product promises (source links, dedupe) |
| `test_adaptation`, `test_telemetry` | Self-annealing loop, failure taxonomy, drift thresholds |
| `test_api` | Every FastAPI route, job lifecycle (queued -> done / failed), validation, 404s, health |
| `test_cli` | Every CLI subcommand, exit codes, bad-input handling, adapt approve/rollback |
| `test_brave` | Brave connector on mocked HTTP: parsing, retry policy, malformed responses |
| `test_faults` | Dead/partial connectors degrade the run instead of killing or faking it |
| `test_ci_missions` | All 5 competitive-intelligence missions offline: source links, class-before-relevance ordering, duplicate/syndication collapse, markup stripping, off-topic gating, vendor comparison pages not treated as first-party, contradiction/confidence consistency, golden briefs |

## CLI exit codes (`python -m research_os run`)

| Code | Meaning |
|---|---|
| 0 | Ran (without `--strict`, this includes "nothing surfaced") |
| 2 | Bad input: unknown connector, unreadable mission, missing LLM key |
| 3 | `--strict` only: nothing retrieved or nothing surfaced. Use this in schedulers. |
| 4 | The memory database is corrupt, unreadable or unwritable |

`drift` exits 1 when a drift threshold is breached.

## Run the API on port 8000

```powershell
cd C:\Users\Admin\projects\AGGRO-Algov2
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --port 8000
```

- Interactive docs: http://127.0.0.1:8000/docs
- Health (point uptime monitors here, returns 503 if a database cannot open): http://127.0.0.1:8000/api/health
- There is no web dashboard; `/` returns 404 by design. Briefs are at `/api/briefs/`.

Runtime paths (defaults in parentheses): `AGGRO_MEMORY_DB` (`research-memory.sqlite`),
`AGGRO_JOBS_DB` (`aggro-jobs.sqlite`), `AGGRO_TELEMETRY_DIR` (`telemetry/`).
Copy `.env.example` to `.env` for API keys.

## Known gaps (backlog for later phases)

- Offline fixtures cannot model angle-specific retrieval (connectors only see the query
  text), so the disconfirming angle always reads as empty offline and logs a
  `coverage_failure`. Live runs are the only test of that angle.
- Contradiction detection is lexical (`_CONTRA_CUES` in `briefing.py`: "does not", "fails",
  "myth", ...). Ordinary sentences containing those words are listed under "What contradicts
  it". Needs a smarter signal before briefs are sold as contradiction-aware.
- `GET /api/briefs/{id}` returns the mission's top evidence across all runs, not the evidence
  of that specific brief.
- A mission whose first run crashes is only visible through `/api/missions/{id}/jobs`;
  `GET /api/missions/{id}` returns 404 because nothing reached memory.
- `run_mission` mutates the caller's `Mission` (vocabulary seed, novelty requirement).
- Competitor marketing pages (e.g. a vendor's own "vs" comparison page) can be classed as
  `primary`; review `source-classes.yaml` before using briefs as sales proof.
- Self-annealing proposals always wait for operator approval; an autonomy policy is undecided.

## Synthetic CI fixtures

`tests/fixtures/ci/*.json` holds one invented corpus per CI mission; every title is tagged
`[FIXTURE]`. Run any mission offline against one:

```powershell
$env:AGGRO_FIXTURE_CORPUS="tests/fixtures/ci/mural-vs-miro.json"
.\.venv\Scripts\python.exe -m research_os run --mission missions/mural-vs-miro.yaml --connector fixture --db $env:TEMP\x.sqlite --strict
Remove-Item Env:AGGRO_FIXTURE_CORPUS
```

Golden briefs live in `tests/golden/`. When a change to ranking or briefing is intentional,
regenerate with `$env:UPDATE_GOLDEN="1"; pytest tests/test_ci_missions.py tests/test_promises.py`
and review the diff line by line. Never regenerate just to get green.

Fixtures are test data. Briefs built from them must never be shown as market intelligence.

## Batch runner and live findings

```powershell
.\.venv\Scripts\python.exe -m research_os.runner --missions missions\hubspot-vs-salesforce.yaml missions\mural-vs-miro.yaml `
  --connector brave --brief auto --cycles 2 --out-dir C:\Users\Admin\aggro-soak
```

Writes one JSON line per run to `<out-dir>/runs.jsonl` and every brief to `<out-dir>/briefs/`;
exits non-zero if any run failed. It uses its own memory DB and telemetry dir under `--out-dir`.

First live batch (2026-11-29, 5 CI missions x 2 cycles, Brave + Gemini, ~80 Brave calls):
10/10 runs exited 0, no LLM fallbacks, every brief had all links in `## Sources`, memory worked
(novelty 100% -> 0% on the repeat). Open findings from it:

- **Domain concentration (fixed in 3c).** Top-6 for the Salesforce mission was six salesforce.com
  pages. Now: results beyond `AGGRO_DOMAIN_CAP` (default 2, 0 disables) per domain move behind every
  result within its cap (overflow is kept as fallback when few domains exist), and
  about/history/careers/press-style pages take a 0.30 `boilerplate_page` penalty.
- **LLM briefs cited without links (fixed in 3c).** `(domain, class)` and backticked
  `domain, class` tags are now rewritten to links to the best surfaced result for that domain.
  The class-label enforcer previously missed the backticked form entirely; it now covers it.
- **Reruns collapse to a two-sentence "nothing new" brief** (by prompt design) for 3 of 5
  missions. Fine for monitoring; a buyer may expect a standing summary too.
- **One run took 94 s vs ~20 s typical** (mural-vs-miro, cycle 1). Per-stage timing and Brave
  retry counts are not recorded, so the cause is unknown.
- **Self-annealing proposals queue for approval** (one `query_family_regeneration` appeared on
  the second cycle) and nothing consumes them in an unattended run.

## Autonomous operation (Phase 5)

`scripts/nightly.ps1` runs the five CI missions on Brave with `--brief auto` and appends to
`C:\Users\Admin\aggro-nightly\` (`runs.jsonl`, `briefs/`, `memory.sqlite`, `nightly.log`,
`heartbeat.json`). Windows Task Scheduler task **AGGRO-Nightly** runs it Mon/Wed/Fri 02:30, and
catches up at next login if the PC was off.

```powershell
# register (once)
$a = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\Users\Admin\projects\AGGRO-Algov2\scripts\nightly.ps1"
$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Wednesday,Friday -At 2:30AM
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName AGGRO-Nightly -Action $a -Trigger $t -Settings $s
# disable / remove
Disable-ScheduledTask AGGRO-Nightly ; Unregister-ScheduledTask AGGRO-Nightly -Confirm:$false
```

- **Heartbeat / monitor:** `python -m research_os.runner --check-heartbeat --out-dir <dir> [--max-age-hours 80]`
  exits 0 healthy, 1 stale or last batch failed, 2 no heartbeat. Mon/Wed/Fri cadence means the
  gap can be ~72 h, so use a limit of about 80 h for this schedule (default is 26 h for a nightly one).
- **Stage timing:** each run prints and records `timing: retrieve / brief / total` and per-connector
  seconds. Finding: the 94-103 s outliers were Gemini latency (brief_s), not retrieval.
- **LLM degradation** is now recorded with its reason (`llm_error` in the run record, `llm: DEGRADED` on
  stderr). `LLM_TIMEOUT` (default 90 s) sets the per-request timeout.
- **Proposal policy:** only `connector_routing` and `briefing_length_target` auto-apply. Everything
  that changes ranking or queries waits for `research-os adapt --approve <version>`; a test pins the
  auto set so widening it is a deliberate change. The batch prints pending proposals.
- **Cost:** Brave replaced its free tier with $5/month of credit (~1,000 queries), then bills the card.
  One nightly batch is ~40 queries, so Mon/Wed/Fri is ~520/month. Daily would be ~1,200 and incur charges.
- **Optional Sentry:** if `SENTRY_DSN` is set and `sentry-sdk` is installed, a failed batch is reported.

## Operations report and LLM failover

```powershell
.\.venv\Scripts\python.exe -m research_os.rollup --out-dir C:\Users\Admin\aggro-nightly --days 14 --write ops-report.md
```

Computed only from `runs.jsonl`: completion rate, share of briefs the LLM actually wrote, median/p95
duration split into retrieval vs brief time, per-mission table, pending proposals. Failures and
fallbacks are reported alongside successes.

First unattended nightly (2026-11-30, 5 missions): 5/5 completed, but only 1/5 briefs came from the
LLM; the others fell back after Gemini's flash tier timed out or returned 503 (brief time 17-225 s
vs retrieval 8 s). Direct probes the next day: most flash models 503, `gemini-3.5-flash-lite`
answered in 1-2 s and wrote a good brief. So:

- `LLM_FALLBACK_MODELS` (comma list; default for Gemini: `gemini-3.5-flash-lite`; empty disables)
  is tried in order when the primary model fails. An explicit `--llm-model` is never swapped.
- A read timeout is no longer retried 3x (that was up to ~5 min per mission); it fails over.
- The model that wrote each brief is recorded as `llm_model` in the run record and shown in the report.
