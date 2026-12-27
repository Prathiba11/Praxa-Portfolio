"""Is the server up, and what is it running.

Deliberately cheap: no model call, no database, no retrieval. A health check
that can fail for an interesting reason is a health check that will, and the
question it answers is only "did the process start and is it serving".

`tracing` is here because it is the one setting whose effect is invisible from
the outside. Everything else about a misconfiguration shows up as an error;
tracing being off shows up as an empty LangSmith project an hour later.

`/health/database` is the one exception, and a separate route so `/health`
stays cheap. It runs `SELECT 1` and nothing else, for two callers: a person
checking a deployment, and the keep-alive job (`.github/workflows/keep-alive.yml`)
- Supabase pauses a free project after a week with no database activity, and a
paused project means nobody can sign in to the demo. It is public, like
`/health`, and reads no rows; a result is reused for 30 seconds, so calling it
in a loop cannot turn into load on the database.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from threading import Lock
from time import monotonic

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.api.schemas import HealthResponse
from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError
from career_copilot.core.logging import get_logger
from career_copilot.core.tracing import tracing_active
from career_copilot.storage.db import get_engine

__all__ = ["router"]

router = APIRouter(tags=["health"])

log = get_logger(__name__)

_DATABASE_CACHE_SECONDS = 30.0
_last_check: tuple[float, bool] | None = None
_check_lock = Lock()


def _version() -> str:
    """The installed version, or a marker that says it is not installed."""
    try:
        return version("career-copilot")
    except PackageNotFoundError:
        return "0.0.0+source"


def _trace_url(endpoint: str) -> str:
    """Turn the LangSmith API host into the one a person can open.

    The API lives at `eu.api.smith.langchain.com`; the interface is the same
    host without the `api.` part. Getting this wrong is the single most common
    LangSmith misconfiguration, which is why the value is computed here rather
    than left for someone to type into a link.
    """
    default = "https://smith.langchain.com"
    if not endpoint:
        return default
    host = endpoint.replace("https://", "").replace("http://", "").strip("/")
    if not host.endswith("smith.langchain.com"):
        return default
    return f"https://{host.replace('api.', '', 1)}"


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    active = tracing_active()
    settings = get_settings()
    return HealthResponse(
        status="ok",
        version=_version(),
        tracing=active,
        tracing_project=settings.langsmith_project if active else None,
        tracing_url=_trace_url(settings.langsmith_endpoint) if active else None,
    )


def _database_answers() -> bool:
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, CopilotError) as exc:
        log.warning("database health check failed", extra={"error": type(exc).__name__})
        return False
    return True


@router.get("/health/database")
def database_health() -> JSONResponse:
    """`SELECT 1` against the configured database: 200 if it answered, 503 if not."""
    global _last_check
    with _check_lock:
        now = monotonic()
        if _last_check is None or now - _last_check[0] > _DATABASE_CACHE_SECONDS:
            _last_check = (now, _database_answers())
        healthy = _last_check[1]
    backend = get_settings().storage_backend
    return JSONResponse(
        {"status": "ok" if healthy else "unavailable", "backend": backend},
        status_code=200 if healthy else 503,
    )
