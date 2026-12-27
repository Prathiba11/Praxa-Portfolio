"""The daily job agent, from the page and from the scheduler.

Two routers, because two different callers reach it:

- **`router`** - for the signed-in person: what today's run did, the on/off
  switch, and Run now. Mounted behind sign-in like every other router, so each
  call sees and starts only that account's run.
- **`scheduled_router`** - for Google Cloud Scheduler, which has no sign-in.
  It sends a shared key (`CC_AGENT_KEY`, held in Secret Manager) instead, and
  without the right key nothing runs. With no key configured at all the route
  refuses everything: a missing setting fails closed, not open.
"""

from __future__ import annotations

import hmac
from typing import Annotated, Literal, cast, get_args

from fastapi import APIRouter, Header, HTTPException
from pydantic import Field

from career_copilot.agent import daily
from career_copilot.api.schemas import Camel
from career_copilot.core.config import get_settings
from career_copilot.core.logging import get_logger
from career_copilot.storage.db import init_db
from career_copilot.storage.models import AgentRun

__all__ = ["router", "scheduled_router"]

log = get_logger(__name__)

router = APIRouter(prefix="/agent", tags=["agent"])
scheduled_router = APIRouter(prefix="/agent", tags=["agent"])

StepStatusValue = Literal["done", "skipped", "failed"]
RunStatusValue = Literal["running", "done", "skipped", "failed"]


class StepOut(Camel):
    key: str
    label: str
    status: StepStatusValue
    detail: str
    seconds: float


class MatchOut(Camel):
    job_id: str
    title: str
    company: str
    score: float
    verdict: str
    #: What in it goes against your priorities, in words. Empty when nothing
    #: known does - not a promise that everything fits.
    flags: list[str] = Field(default_factory=list)


class RunOut(Camel):
    id: str
    day: str
    trigger: str
    status: RunStatusValue
    steps: list[StepOut]
    matches: list[MatchOut]
    fetched: int
    added: int
    scored: int
    strong: int
    started_at: str
    finished_at: str | None


class AgentStatus(Camel):
    """Everything the Home page shows about the agent, in one call."""

    enabled: bool
    daily_scores: int
    #: Today's run, if there was one.
    today: RunOut | None
    #: The most recent run, today's or an earlier one.
    latest: RunOut | None
    #: Run now is offered while today has no run yet - or only one that
    #: stopped at the check and so did nothing.
    can_run_now: bool


class AgentSettingsIn(Camel):
    enabled: bool


class BatchOut(Camel):
    ran: int
    remaining: int


def _run_out(run: AgentRun | None) -> RunOut | None:
    if run is None:
        return None
    status = cast(
        RunStatusValue, run.status if run.status in get_args(RunStatusValue) else "failed"
    )
    return RunOut(
        id=run.id,
        day=run.day,
        trigger=run.trigger,
        status=status,
        steps=[
            StepOut(
                key=step.key,
                label=step.label,
                status=step.status,
                detail=step.detail,
                seconds=step.seconds,
            )
            for step in daily.steps_of(run)
        ],
        matches=[
            MatchOut(
                job_id=match.job_id,
                title=match.title,
                company=match.company,
                score=match.score,
                verdict=match.verdict,
                flags=list(match.flags),
            )
            for match in daily.matches_of(run)
        ],
        fetched=run.fetched,
        added=run.added,
        scored=run.scored,
        strong=run.strong,
        started_at=run.started_at.isoformat(),
        finished_at=run.finished_at.isoformat() if run.finished_at else None,
    )


def _status() -> AgentStatus:
    init_db()
    today = daily.run_today()
    return AgentStatus(
        enabled=daily.is_enabled(),
        daily_scores=get_settings().agent_daily_scores,
        today=_run_out(today),
        latest=_run_out(daily.latest_run()),
        can_run_now=today is None or today.status == daily.SKIPPED,
    )


@router.get("", response_model=AgentStatus)
def agent_status() -> AgentStatus:
    return _status()


@router.put("/settings", response_model=AgentStatus)
def agent_settings(payload: AgentSettingsIn) -> AgentStatus:
    init_db()
    daily.set_enabled(payload.enabled)
    return _status()


@router.post("/run", response_model=RunOut)
def run_now() -> RunOut:
    """Today's run for this account, now. Once a day: a second press returns
    the run that already happened rather than spending the budget twice."""
    run, _started = daily.run_for_current_owner("manual")
    out = _run_out(run)
    if out is None:
        raise HTTPException(status_code=500, detail="The run finished but could not be read.")
    return out


@scheduled_router.post("/scheduled-run", response_model=BatchOut)
def scheduled_run(
    x_praxa_agent_key: Annotated[str, Header()] = "",
) -> BatchOut:
    """The morning run for every account that is due, started by the scheduler.

    Called several times each morning; each call carries on where the last one
    stopped (`daily.run_due`). The key is compared in constant time, and a
    wrong one gets the same answer as a missing one.
    """
    expected = get_settings().agent_key.get_secret_value()
    if not expected:
        raise HTTPException(status_code=503, detail="The scheduled run is not configured.")
    if not hmac.compare_digest(x_praxa_agent_key.encode(), expected.encode()):
        log.warning("scheduled run refused: wrong or missing key")
        raise HTTPException(status_code=401, detail="Not allowed.")
    report = daily.run_due()
    log.info("scheduled run", extra={"ran": report.ran, "remaining": report.remaining})
    return BatchOut(ran=report.ran, remaining=report.remaining)
