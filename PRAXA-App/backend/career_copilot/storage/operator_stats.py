"""What the operator sees: spending and ratings across every account.

Everything else in `storage/` sees one account at a time, by construction. This
module is the deliberate exception, and it is kept small and read-only so the
exception stays easy to audit:

- **It only reads.** No function here writes a row.
- **It reads on a plain connection**, as the connecting role, outside the
  per-account owner filter and row-level security - the same way the monthly
  ceiling already sums every account's spending (`allowance.month_total_usd`).
- **People appear as pseudonyms.** An account is shown as `user-` and eight
  hex characters of a hash of its id: stable, so the same person is the same
  row on every visit, but not their e-mail address. The operator needs to see
  that one account is spending a lot, not who it is.
- **Ratings carry the rated question and answer**, because a thumbs-down is
  useless without them. Both were masked for personal data before they were
  stored (`api/routes/feedback.py`), and `docs/ethics.md` says the operator
  can read them.

Only `api/routes/operator.py` imports this, behind the operator check.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.core.config import get_settings
from career_copilot.core.logging import get_logger
from career_copilot.storage.db import StorageError, get_engine
from career_copilot.storage.models import ResponseFeedback, UsageDay

__all__ = [
    "AccountUse",
    "FeedbackReport",
    "RatedAnswer",
    "Spending",
    "feedback_report",
    "pseudonym",
    "registered_accounts",
    "spending",
]

log = get_logger(__name__)

#: How far back the rating report looks.
FEEDBACK_DAYS = 30
#: How many of the most recent thumbs-down to show in full.
RECENT_UNHELPFUL = 10
_CLIP = 400


def pseudonym(owner_id: str) -> str:
    """A stable name for an account that is not its e-mail address."""
    return "user-" + hashlib.sha256(owner_id.encode()).hexdigest()[:8]


@dataclass(frozen=True)
class AccountUse:
    who: str
    calls_today: int
    cost_today_usd: float
    calls_month: int
    cost_month_usd: float
    last_active: str


@dataclass(frozen=True)
class Spending:
    calls_today: int
    cost_today_usd: float
    cost_month_usd: float
    active_today: int
    active_month: int
    accounts: list[AccountUse] = field(default_factory=list)


def spending(today: date | None = None) -> Spending:
    """Today's and this month's model calls and cost, in total and per account."""
    day = today or datetime.now(UTC).date()
    month_start = day.replace(day=1).isoformat()
    statement = (
        select(
            UsageDay.owner_id,
            UsageDay.day,
            UsageDay.calls,
            UsageDay.cost_usd,
        )
        .where(UsageDay.day >= month_start)
        .where(UsageDay.day <= day.isoformat())
    )
    try:
        with get_engine().connect() as connection:
            rows = connection.execute(statement).all()
    except SQLAlchemyError as exc:
        raise StorageError(f"could not read spending ({type(exc).__name__})") from exc

    per_owner: dict[str, dict[str, float | int | str]] = {}
    for owner, row_day, calls, cost in rows:
        entry = per_owner.setdefault(
            owner,
            {"calls_today": 0, "cost_today": 0.0, "calls_month": 0, "cost_month": 0.0, "last": ""},
        )
        entry["calls_month"] = int(entry["calls_month"]) + int(calls)
        entry["cost_month"] = float(entry["cost_month"]) + float(cost)
        entry["last"] = max(str(entry["last"]), str(row_day))
        if row_day == day.isoformat():
            entry["calls_today"] = int(entry["calls_today"]) + int(calls)
            entry["cost_today"] = float(entry["cost_today"]) + float(cost)

    accounts = sorted(
        (
            AccountUse(
                who=pseudonym(owner),
                calls_today=int(entry["calls_today"]),
                cost_today_usd=round(float(entry["cost_today"]), 6),
                calls_month=int(entry["calls_month"]),
                cost_month_usd=round(float(entry["cost_month"]), 6),
                last_active=str(entry["last"]),
            )
            for owner, entry in per_owner.items()
        ),
        key=lambda use: (use.cost_month_usd, use.calls_month),
        reverse=True,
    )
    return Spending(
        calls_today=sum(use.calls_today for use in accounts),
        cost_today_usd=round(sum(use.cost_today_usd for use in accounts), 6),
        cost_month_usd=round(sum(use.cost_month_usd for use in accounts), 6),
        active_today=sum(1 for use in accounts if use.calls_today > 0),
        active_month=len(accounts),
        accounts=accounts,
    )


def registered_accounts() -> int | None:
    """How many accounts exist. None where that cannot be known (no Supabase)."""
    if get_settings().storage_backend != "supabase":
        return None
    try:
        with get_engine().connect() as connection:
            return int(connection.execute(text("SELECT count(*) FROM auth.users")).scalar_one())
    except SQLAlchemyError as exc:
        log.warning("could not count accounts", extra={"error": type(exc).__name__})
        return None


@dataclass(frozen=True)
class RatedAnswer:
    who: str
    mode: str
    model: str
    question: str
    answer: str
    created_at: datetime


@dataclass(frozen=True)
class FeedbackReport:
    days: int
    votes: int
    unhelpful: int
    accounts: int
    #: (name, votes, unhelpful) per mode and per model, most votes first.
    by_mode: list[tuple[str, int, int]]
    by_model: list[tuple[str, int, int]]
    recent_unhelpful: list[RatedAnswer]

    @property
    def unhelpful_share(self) -> float:
        return self.unhelpful / self.votes if self.votes else 0.0


def _clip(text_value: str) -> str:
    cleaned = " ".join(text_value.split())
    return cleaned if len(cleaned) <= _CLIP else cleaned[: _CLIP - 1] + "…"


def _tally(rows: list[tuple[str, str]]) -> list[tuple[str, int, int]]:
    votes: Counter[str] = Counter()
    down: Counter[str] = Counter()
    for name, rating in rows:
        votes[name] += 1
        if rating == "down":
            down[name] += 1
    return [(name, count, down[name]) for name, count in votes.most_common()]


def feedback_report(now: datetime | None = None) -> FeedbackReport:
    """Every rating of the last `FEEDBACK_DAYS` days, across accounts."""
    since = (now or datetime.now(UTC)) - timedelta(days=FEEDBACK_DAYS)
    statement = (
        select(
            ResponseFeedback.owner_id,
            ResponseFeedback.rating,
            ResponseFeedback.mode,
            ResponseFeedback.model,
            ResponseFeedback.question,
            ResponseFeedback.answer,
            ResponseFeedback.created_at,
        )
        .where(ResponseFeedback.created_at >= since)
        .order_by(ResponseFeedback.created_at.desc())
    )
    try:
        with get_engine().connect() as connection:
            rows = connection.execute(statement).all()
    except SQLAlchemyError as exc:
        raise StorageError(f"could not read ratings ({type(exc).__name__})") from exc

    unhelpful_rows = [row for row in rows if row.rating == "down"]
    return FeedbackReport(
        days=FEEDBACK_DAYS,
        votes=len(rows),
        unhelpful=len(unhelpful_rows),
        accounts=len({row.owner_id for row in rows}),
        by_mode=_tally([(row.mode, row.rating) for row in rows]),
        by_model=_tally([(row.model, row.rating) for row in rows]),
        recent_unhelpful=[
            RatedAnswer(
                who=pseudonym(row.owner_id),
                mode=row.mode,
                model=row.model,
                question=_clip(row.question),
                answer=_clip(row.answer),
                created_at=row.created_at,
            )
            for row in unhelpful_rows[:RECENT_UNHELPFUL]
        ],
    )
