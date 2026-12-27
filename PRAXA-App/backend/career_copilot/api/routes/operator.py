"""The operator page: spending, ratings and limits across every account.

Borrowed, as a pattern, from a fellow student's demo: a separate view for the
person who runs the service, showing what it costs, what people think of the
answers, and the limits that keep it affordable - with a cheaper model taking
over before anyone hits a wall.

Every route here sits behind `require_operator`, on top of the sign-in every
protected router already has. People are shown by pseudonym
(`storage.operator_stats.pseudonym`), never by e-mail address.

**What the operator can change, and what not.** The daily allowance per
account and economy mode (when, and to which model) can be changed here, and
take effect on the next call on every server instance. The monthly ceiling
cannot: a budget that can be raised from inside the application it restrains
is not a budget. It stays a deployment setting, with the hard limit on the
OpenRouter key behind it.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from career_copilot.api.operator import require_operator
from career_copilot.api.routes.settings import MODEL_IDS
from career_copilot.api.schemas import Camel
from career_copilot.core.config import get_settings
from career_copilot.core.usage import month_to_date_usd
from career_copilot.storage import limits, operator_stats
from career_copilot.storage.db import init_db

__all__ = ["router"]

router = APIRouter(tags=["operator"], prefix="/operator", dependencies=[Depends(require_operator)])


class LimitsOut(Camel):
    daily_model_calls: int
    economy_at_percent: int
    economy_model: str
    #: Calls used when economy mode starts; None when it is off.
    economy_from_calls: int | None
    #: Which values the operator changed; the rest are deployment settings.
    overridden: list[str]
    #: The deployment's own values, for "reset to default".
    defaults: dict[str, int | str]
    #: Not editable here - see the module docstring.
    monthly_budget_usd: float
    models: list[str]


class LimitsUpdate(Camel):
    """None for a field puts it back to the deployment setting."""

    daily_model_calls: int | None = Field(default=None, ge=1, le=5_000)
    economy_at_percent: int | None = Field(default=None, ge=1, le=100)
    economy_model: str | None = None


class AccountUseOut(Camel):
    who: str
    calls_today: int
    cost_today_usd: float
    calls_month: int
    cost_month_usd: float
    last_active: str
    in_economy: bool


class OverviewOut(Camel):
    registered_accounts: int | None
    active_today: int
    active_month: int
    calls_today: int
    cost_today_usd: float
    cost_month_usd: float
    #: The month's spend as the monthly ceiling sees it: the larger of the
    #: usage log and the per-account days in the database.
    month_to_date_usd: float
    monthly_budget_usd: float
    accounts: list[AccountUseOut]
    limits: LimitsOut


class TallyOut(Camel):
    name: str
    votes: int
    unhelpful: int


class RatedAnswerOut(Camel):
    who: str
    mode: str
    model: str
    question: str
    answer: str
    created_at: datetime


class FeedbackOut(Camel):
    days: int
    votes: int
    unhelpful: int
    unhelpful_share: float
    accounts: int
    by_mode: list[TallyOut]
    by_model: list[TallyOut]
    recent_unhelpful: list[RatedAnswerOut]


def _limits_out() -> LimitsOut:
    settings = get_settings()
    in_force = limits.current()
    return LimitsOut(
        daily_model_calls=in_force.daily_model_calls,
        economy_at_percent=in_force.economy_at_percent,
        economy_model=in_force.economy_model,
        economy_from_calls=in_force.economy_from,
        overridden=sorted(in_force.overridden),
        defaults={
            "dailyModelCalls": settings.daily_model_calls,
            "economyAtPercent": settings.economy_at_percent,
            "economyModel": settings.economy_model,
        },
        monthly_budget_usd=settings.monthly_budget_usd,
        models=list(MODEL_IDS),
    )


@router.get("/overview", response_model=OverviewOut)
def overview() -> OverviewOut:
    init_db()
    spent = operator_stats.spending()
    in_force = _limits_out()
    economy_from = in_force.economy_from_calls
    return OverviewOut(
        registered_accounts=operator_stats.registered_accounts(),
        active_today=spent.active_today,
        active_month=spent.active_month,
        calls_today=spent.calls_today,
        cost_today_usd=spent.cost_today_usd,
        cost_month_usd=spent.cost_month_usd,
        # The larger of the two records: the usage log the monthly ceiling
        # reads, and the per-account days in the database.
        month_to_date_usd=max(month_to_date_usd(), spent.cost_month_usd),
        monthly_budget_usd=get_settings().monthly_budget_usd,
        accounts=[
            AccountUseOut(
                who=use.who,
                calls_today=use.calls_today,
                cost_today_usd=use.cost_today_usd,
                calls_month=use.calls_month,
                cost_month_usd=use.cost_month_usd,
                last_active=use.last_active,
                in_economy=economy_from is not None and use.calls_today >= economy_from,
            )
            for use in spent.accounts
        ],
        limits=in_force,
    )


@router.get("/feedback", response_model=FeedbackOut)
def feedback() -> FeedbackOut:
    init_db()
    report = operator_stats.feedback_report()
    return FeedbackOut(
        days=report.days,
        votes=report.votes,
        unhelpful=report.unhelpful,
        unhelpful_share=round(report.unhelpful_share, 4),
        accounts=report.accounts,
        by_mode=[TallyOut(name=n, votes=v, unhelpful=u) for n, v, u in report.by_mode],
        by_model=[TallyOut(name=n, votes=v, unhelpful=u) for n, v, u in report.by_model],
        recent_unhelpful=[
            RatedAnswerOut(
                who=item.who,
                mode=item.mode,
                model=item.model,
                question=item.question,
                answer=item.answer,
                created_at=item.created_at,
            )
            for item in report.recent_unhelpful
        ],
    )


@router.put("/limits", response_model=LimitsOut)
def set_limits(payload: LimitsUpdate) -> LimitsOut:
    """Change the daily allowance and economy mode for every account."""
    economy_model = payload.economy_model
    if economy_model is not None and economy_model not in MODEL_IDS:
        # The same closed list as the Settings page, for the same reason: a
        # model id the account cannot reach fails every call it is given.
        raise HTTPException(
            status_code=400, detail=f"'{economy_model}' is not one of the models this build offers."
        )
    init_db()
    limits.save(
        daily_model_calls=payload.daily_model_calls,
        economy_at_percent=payload.economy_at_percent,
        economy_model=economy_model,
    )
    return _limits_out()
