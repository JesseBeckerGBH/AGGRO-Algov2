"""Runtime paths for the API, overridable through the environment.

AGGRO_MEMORY_DB  research-os memory (missions, results, briefings)
AGGRO_JOBS_DB    API job-queue lifecycle table
Read at call time (not import time) so tests and deployments can redirect them.
"""

from __future__ import annotations

import os


def memory_path() -> str:
    return os.environ.get("AGGRO_MEMORY_DB", "research-memory.sqlite")


def jobs_path() -> str:
    return os.environ.get("AGGRO_JOBS_DB", "aggro-jobs.sqlite")
