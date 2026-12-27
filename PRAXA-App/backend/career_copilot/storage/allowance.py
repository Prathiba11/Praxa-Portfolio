"""The free daily allowance: how many model calls one account may make per day.

Open sign-up runs on the owner's OpenRouter key, so anyone who registers can
spend her money. Three layers stop that going wrong, and this is the first:

1. **Per account, per day** (here). `CC_DAILY_MODEL_CALLS` calls, reset at
   midnight UTC. Running out is a friendly "come back tomorrow", not an error
   page.
2. **Per server, per month** (`core/usage.py`). The monthly ceiling over every
   account's spending, in case many accounts each stay under their allowance.
3. **On the key itself.** A hard monthly limit set in OpenRouter, which no bug
   in this code can spend past.

Checked before every model call and counted after it, from `core.llm` - the
one door every call goes through - so no feature can forget to. With sign-in
off there is one local user on their own machine, and no allowance.

The count can overshoot by the number of calls that were in flight at once
when it reached the limit: checking and counting are two steps. A handful of
calls over, once, is the cost of not holding a lock across a model request.

**Economy mode** sits in front of the hard stop. Once an account has used
`CC_ECONOMY_AT_PERCENT` of its day, its calls go to `CC_ECONOMY_MODEL` - a
cheaper model that still answers - until the allowance resets. People keep
working instead of hitting a wall, and the day costs less. Two kinds of call
never step down: the document critic, whose whole value is being a different
model from the writer, and calls that name a model on purpose for a
measurement (`operator_run`). The operator page can change all three numbers
without a redeploy (`storage.limits`).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.core.config import get_settings
from career_copilot.core.errors import AllowanceExceededError
from career_copilot.core.logging import get_logger
from career_copilot.storage import limits
from career_copilot.storage.db import StorageError, get_engine, session_scope
from career_copilot.storage.models import UsageDay

__all__ = [
    "Allowance",
    "agent_calls",
    "check",
    "count",
    "is_unlimited",
    "keeps_model",
    "month_total_usd",
    "operator_run",
    "set_unlimited",
    "step_down",
    "today",
]

log = get_logger(__name__)

#: True while the daily job agent is making calls for an account.
_AGENT: ContextVar[bool] = ContextVar("praxa_agent_calls", default=False)


@contextmanager
def agent_calls() -> Iterator[None]:
    """Calls made inside this block are the daily agent's, not the person's.

    They do not use up the account's own allowance - the person did not make
    them, and the agent has its own fixed budget per account per day
    (`agent/daily.py`). Their **cost is still recorded** on the account's day,
    so the server's monthly ceiling, which sums those costs, still sees every
    cent the agent spends.
    """
    token = _AGENT.set(True)
    try:
        yield
    finally:
        _AGENT.reset(token)


#: True while the operator runs a script of their own - an evaluation, a
#: labelling run (`operator_run`).
_OPERATOR: ContextVar[bool] = ContextVar("praxa_operator_run", default=False)


@contextmanager
def operator_run() -> Iterator[None]:
    """Calls made inside this block are the operator's own measurement runs.

    An evaluation makes hundreds of calls - more than a day's allowance - and
    it measures specific models. So inside this block the allowance neither
    refuses nor counts, and nothing steps down to the economy model: a run
    that silently switched models halfway would measure the wrong thing, and
    the retrieval grader fails open, so a run that hit the limit would report
    "ungraded" as if that were a result. **Costs are still recorded** - the
    monthly ceiling, and the hard limit on the key, still see every cent.
    """
    token = _OPERATOR.set(True)
    try:
        yield
    finally:
        _OPERATOR.reset(token)


#: True for requests from the operator - the person who runs the service.
_UNLIMITED: ContextVar[bool] = ContextVar("praxa_unlimited", default=False)


def set_unlimited() -> None:
    """Exempt the rest of this request from the daily allowance and economy mode.

    For the operator, set where the request is let in (`api.auth`). The person
    building and running PRAXA is not a stranger on her own key, and a limit
    that stops her mid-task while she works on it protects nothing. Calls are
    still counted and their cost recorded, so the operator page shows her use
    too, and the monthly ceiling and the hard limit on the key still apply.
    Not reset: the request's context ends with the request.
    """
    _UNLIMITED.set(True)


def is_unlimited() -> bool:
    return _UNLIMITED.get()


#: Operations that keep the model they asked for, whatever the allowance says.
#: The critic is the point of having two models; stepping it down to the
#: economy model could make it the same model as a stepped-down writer.
_NEVER_STEP_DOWN = frozenset({"review_document"})


@dataclass(frozen=True)
class Allowance:
    used: int
    limit: int
    resets_at: datetime
    #: Calls used when economy mode starts (`Limits.economy_from`); None when off.
    economy_from: int | None = None
    economy_model: str = ""

    @property
    def left(self) -> int:
        return max(0, self.limit - self.used)

    @property
    def in_economy(self) -> bool:
        return self.economy_from is not None and self.used >= self.economy_from


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _applies() -> bool:
    return get_settings().auth_required


def today() -> Allowance:
    """Today's count for the current account. With sign-in off, never used up."""
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    resets = midnight + timedelta(days=1)
    if not _applies():
        return Allowance(used=0, limit=get_settings().daily_model_calls, resets_at=resets)
    in_force = limits.current()
    with session_scope() as session:
        row = session.scalar(select(UsageDay).where(UsageDay.day == _today()))
        used = row.calls if row is not None else 0
    return Allowance(
        used=used,
        limit=in_force.daily_model_calls,
        resets_at=resets,
        economy_from=in_force.economy_from,
        economy_model=in_force.economy_model,
    )


def check() -> Allowance | None:
    """Call BEFORE a model request. Raises `AllowanceExceededError` when used up.

    Returns the allowance it checked, for `step_down` - or None when no
    allowance applies to this call (sign-in off, the daily agent, an operator
    run), so nothing steps down either.
    """
    if not _applies() or _AGENT.get() or _OPERATOR.get() or _UNLIMITED.get():
        return None
    allowance = today()
    if allowance.used >= allowance.limit:
        raise AllowanceExceededError(
            f"daily allowance used: {allowance.used} of {allowance.limit} calls"
        )
    return allowance


def keeps_model(operation: str) -> bool:
    """Whether this call must use exactly the model it asked for.

    True for the critic (see `_NEVER_STEP_DOWN`) and for everything inside an
    `operator_run`, which names its models in order to measure them. Such a
    call neither steps down to the economy model nor falls back to another
    model when it fails (`core.llm`).
    """
    return _OPERATOR.get() or operation in _NEVER_STEP_DOWN


def step_down(allowance: Allowance | None, requested: str, operation: str) -> str:
    """The model this call should use: the one asked for, or the economy model.

    Steps down only when an allowance was checked for this call, the account
    has passed the economy threshold, and the operation is not one that must
    keep its model. Logged when it happens, so a cheaper answer is never a
    mystery in the log.
    """
    if allowance is None or not allowance.in_economy or keeps_model(operation):
        return requested
    economy = allowance.economy_model.strip()
    if not economy or economy == requested:
        return requested
    log.info(
        "economy mode - using the cheaper model",
        extra={"requested": requested, "used": economy, "operation": operation},
    )
    return economy


def count(cost_usd: float = 0.0) -> None:
    """Call AFTER a model request: one more call, and what it cost.

    An `UPDATE ... SET calls = calls + 1` rather than read-then-write, so two
    calls finishing at once both count. The first call of the day inserts the
    row; if two first calls race, one insert loses to the unique constraint
    and is retried as an update. Counting never fails the request it counts:
    the answer has already been paid for.
    """
    if not _applies():
        return
    calls = 0 if _AGENT.get() or _OPERATOR.get() else 1
    for attempt in range(2):
        try:
            _increment(_today(), max(0.0, cost_usd), calls)
        except StorageError as exc:
            if attempt == 1:
                log.warning("could not count a model call", extra={"detail": exc.detail})
        else:
            return


def _increment(day: str, cost_usd: float, calls: int = 1) -> None:
    with session_scope() as session:
        updated = session.execute(
            update(UsageDay)
            .where(UsageDay.day == day)
            .values(calls=UsageDay.calls + calls, cost_usd=UsageDay.cost_usd + cost_usd)
        )
        if getattr(updated, "rowcount", 0) == 0:
            session.add(UsageDay(day=day, calls=calls, cost_usd=cost_usd))


def month_total_usd() -> float:
    """What every account together has spent this month, from the database.

    The server's monthly ceiling used to read only the usage log, which is a
    file in the container - on Cloud Run each instance has its own, and every
    restart starts a new one empty, so the ceiling would never be reached.
    The daily counts are in the database and outlive every instance.

    Read on a plain connection, not a session: this is the one query that
    must see every account's rows - a sum, never a row - so it runs as the
    connecting role, outside the owner filter and row-level security.
    """
    if not _applies():
        return 0.0
    start = datetime.now(UTC).date().replace(day=1).isoformat()
    statement = select(func.coalesce(func.sum(UsageDay.cost_usd), 0.0)).where(UsageDay.day >= start)
    try:
        with get_engine().connect() as connection:
            return float(connection.execute(statement).scalar_one())
    except SQLAlchemyError as exc:
        log.warning("could not read this month's total", extra={"error": type(exc).__name__})
        return 0.0
