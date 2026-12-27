"""The spending limits in force: the deployment's settings, with the operator's
changes on top.

Three numbers decide how much one account may spend in a day and when it moves
to the cheaper model:

    daily_model_calls     CC_DAILY_MODEL_CALLS    calls per account per day
    economy_at_percent    CC_ECONOMY_AT_PERCENT   share of those, then economy
    economy_model         CC_ECONOMY_MODEL        the cheaper model

The settings are the defaults. The operator page can change any of them
without a redeploy, and the change is a row in the database rather than an
environment variable, so every server instance sees the same limits - an
environment variable changed on one Cloud Run instance would be a different
limit on the other.

Read on every model call (`storage.allowance`), so it is one primary-key
lookup on a plain connection. A database that cannot be read falls back to the
settings: a limit that fails must not stop people working, and the hard limit
on the OpenRouter key is still behind it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.core.config import get_settings
from career_copilot.core.logging import get_logger
from career_copilot.storage.db import StorageError, get_engine
from career_copilot.storage.models import OperatorLimits

__all__ = ["Limits", "current", "save"]

log = get_logger(__name__)

_ROW_ID = 1


@dataclass(frozen=True)
class Limits:
    daily_model_calls: int
    economy_at_percent: int
    economy_model: str
    #: Which of the three the operator changed, so the page can show what is a
    #: deployment default and what is an override.
    overridden: frozenset[str] = frozenset()

    @property
    def economy_from(self) -> int | None:
        """How many calls an account has used when economy mode starts.

        At 70% of ten, the first seven calls use the configured model and the
        eighth is the first to use the economy model.

        None when economy mode is off: 100 percent, or no economy model.
        """
        if self.economy_at_percent >= 100 or not self.economy_model.strip():
            return None
        return max(1, -(-self.daily_model_calls * self.economy_at_percent // 100))


def _defaults() -> Limits:
    settings = get_settings()
    return Limits(
        daily_model_calls=settings.daily_model_calls,
        economy_at_percent=settings.economy_at_percent,
        economy_model=settings.economy_model,
    )


def current() -> Limits:
    """The limits in force right now."""
    defaults = _defaults()
    try:
        with get_engine().connect() as connection:
            row = connection.execute(
                select(
                    OperatorLimits.daily_model_calls,
                    OperatorLimits.economy_at_percent,
                    OperatorLimits.economy_model,
                ).where(OperatorLimits.id == _ROW_ID)
            ).first()
    except (SQLAlchemyError, StorageError) as exc:
        log.warning(
            "could not read the operator limits - using the settings", extra={"error": str(exc)}
        )
        return defaults
    if row is None:
        return defaults

    calls, percent, model = row
    overridden = frozenset(
        name
        for name, value in (
            ("daily_model_calls", calls),
            ("economy_at_percent", percent),
            ("economy_model", model),
        )
        if value is not None
    )
    return Limits(
        daily_model_calls=calls if calls is not None else defaults.daily_model_calls,
        economy_at_percent=percent if percent is not None else defaults.economy_at_percent,
        economy_model=model if model is not None else defaults.economy_model,
        overridden=overridden,
    )


def save(
    *,
    daily_model_calls: int | None,
    economy_at_percent: int | None,
    economy_model: str | None,
) -> Limits:
    """Store the operator's limits. None for a field means "back to the setting".

    Only the operator route calls this, and it writes on a plain connection -
    as the connecting role, outside the per-account session. On Supabase the
    per-account session runs as the application role, which may read this table
    and nothing more (`storage.postgres.READ_ONLY_TABLES`), so a bug in any
    per-account route cannot change the limits either.
    """
    values = {
        "daily_model_calls": daily_model_calls,
        "economy_at_percent": economy_at_percent,
        "economy_model": economy_model,
        "updated_at": datetime.now(UTC),
    }
    try:
        with get_engine().begin() as connection:
            updated = connection.execute(
                update(OperatorLimits).where(OperatorLimits.id == _ROW_ID).values(**values)
            )
            if getattr(updated, "rowcount", 0) == 0:
                connection.execute(insert(OperatorLimits).values(id=_ROW_ID, **values))
    except SQLAlchemyError as exc:
        raise StorageError(f"could not save the operator limits ({type(exc).__name__})") from exc
    log.info(
        "operator limits saved",
        extra={key: value for key, value in values.items() if key != "updated_at"},
    )
    return current()
