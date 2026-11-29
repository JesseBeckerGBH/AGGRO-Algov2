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
