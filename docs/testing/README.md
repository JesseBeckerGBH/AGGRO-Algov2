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

## CLI exit codes (`python -m research_os run`)

| Code | Meaning |
|---|---|
| 0 | Ran (without `--strict`, this includes "nothing surfaced") |
| 2 | Bad input: unknown connector, unreadable mission, missing LLM key |
| 3 | `--strict` only: nothing retrieved or nothing surfaced. Use this in schedulers. |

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

- No offline fixture for the competitive-intelligence missions (the fixture corpus is
  tennis), so CI missions surface 0 results offline. Needed for CI-domain golden briefs.
- `GET /api/briefs/{id}` returns the mission's top evidence across all runs, not the evidence
  of that specific brief.
- A mission whose first run crashes is only visible through `/api/missions/{id}/jobs`;
  `GET /api/missions/{id}` returns 404 because nothing reached memory.
- `run_mission` mutates the caller's `Mission` (vocabulary seed, novelty requirement).
- Competitor marketing pages (e.g. a vendor's own "vs" comparison page) can be classed as
  `primary`; review `source-classes.yaml` before using briefs as sales proof.
- Self-annealing proposals always wait for operator approval; an autonomy policy is undecided.
