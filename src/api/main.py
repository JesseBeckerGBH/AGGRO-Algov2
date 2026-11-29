# src/api/main.py
"""AGGRO FastAPI application entry point.

Starts the thin API wrapper around the research_os engine.

Run locally::

    python -m uvicorn src.api.main:app --port 8000
    # then open http://127.0.0.1:8000/docs (interactive) or /api/health
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from research_os.memory import Memory

from .db import get_job_db
from .routers import briefs, missions
from .settings import memory_path

app = FastAPI(
    title="AGGRO Competitive Intelligence API",
    version="0.1.0",
    description=(
        "Thin REST wrapper around the research_os engine. "
        "Mission content and briefs are stored in research-memory.sqlite "
        "managed by research_os.memory.Memory. "
        "This API owns only async job-queue lifecycle state."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000",
                   "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(missions.router, prefix="/api/missions", tags=["Missions"])
app.include_router(briefs.router,   prefix="/api/briefs",   tags=["Briefs"])


@app.get("/api/health", tags=["Health"])
async def health() -> JSONResponse:
    """Liveness plus a real check that both databases open. Point uptime monitors here."""
    checks: dict[str, str] = {}
    for name, opener in (("memory_db", lambda: Memory(memory_path())),
                         ("jobs_db", get_job_db)):
        try:
            with opener():
                checks[name] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks[name] = f"error: {type(exc).__name__}"
    ok = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if ok else "degraded", "version": app.version, **checks},
        status_code=200 if ok else 503,
    )
