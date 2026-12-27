"""Which model answers, and what it costs.

This is the developer half of the application, deliberately kept out of the way
of the working half. The brief this project is built against says it plainly:
the settings where you pick a model belong somewhere separate, because the
person using a career assistant is not necessarily someone who knows what a
temperature is.

**The model list is closed, and that is a scar rather than a preference.** An
earlier version of this project let `CC_GRADER_MODEL` be any string. It was set
to an id the account could not reach, every grading call returned 404, and
because grading fails open the application went on answering perfectly while
retrieval grading and memory extraction were dead. Nobody noticed for days. A
free-text box here would be the same bug with a nicer interface, so the choice
is a list of ids known to work, and `scripts/check_models.py` remains the way to
prove any of them still does.

**Changes are process-wide and do not survive a restart.** Setting a model here
writes the environment variable the rest of the application reads and clears the
settings cache, which is the same mechanism `.env` uses - so the effect is
immediate and complete, and it is gone when the server stops. That is the right
scope for a single-user desktop application and the wrong one for anything with
two users, which is why it says so in the response rather than pretending the
choice is saved somewhere.

**Only the operator may change them.** Process-wide means every account: once
PRAXA was open to anyone with an e-mail address, any of them could have
switched everybody to the most expensive model. Reading stays open to every
signed-in account - it is how the page shows which model does which job -
and changing needs `require_operator` (`api/operator.py`).
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from career_copilot.api.operator import is_operator, require_operator
from career_copilot.api.schemas import Camel
from career_copilot.core.config import get_settings
from career_copilot.core.logging import get_logger
from career_copilot.core.roles import ROLES, model_for, uses_answer_model
from career_copilot.core.tracing import tracing_active

__all__ = ["MODEL_IDS", "router"]

log = get_logger(__name__)

router = APIRouter(tags=["settings"], prefix="/settings")


class ModelOption(Camel):
    id: str
    label: str
    provider: str
    #: USD per million tokens, which is the unit people compare in. The config
    #: stores per-thousand because that is what the provider quotes.
    input_per_mtok: float
    output_per_mtok: float
    note: str
    #: What this one is good at and what to watch for, in this application's
    #: terms rather than in benchmark scores. These are working notes, not
    #: measurements - the only measured comparison in this project is the
    #: retrieval evaluation, and it compares settings rather than models.
    strengths: list[str]
    caution: str


#: Five models from three providers, all reachable through OpenRouter with one
#: key. Every id here answered on the owner's key on 6 Oct 2026
#: (`scripts/check_models.py --try`); the previous list carried three ids that
#: key no longer serves - Gemini 2.0 Flash, Claude 3.5 Haiku and Llama 3.3 -
#: and each failed with a 404 (W38). Prices are OpenRouter's list prices, which
#: the charges in the usage log match; the ledger records the real cost.
_CATALOGUE: tuple[ModelOption, ...] = (
    ModelOption(
        id="openai/gpt-4o-mini",
        label="GPT-4o mini",
        provider="OpenAI",
        input_per_mtok=0.15,
        output_per_mtok=0.60,
        note="The default. Fast, cheap, reliable at tool calling.",
        strengths=[
            "Follows the tool schemas without drifting",
            "Returns the strict JSON the grader parses",
            "Every evaluation in this project was run on it",
        ],
        caution="Weakest here on long documents - a two-page CV plus a long posting is near the edge of where it stays sharp.",
    ),
    ModelOption(
        id="openai/gpt-4.1-mini",
        label="GPT-4.1 mini",
        provider="OpenAI",
        input_per_mtok=0.40,
        output_per_mtok=1.60,
        note="A newer OpenAI model with a much longer context.",
        strengths=[
            "Long CVs and postings fit with room to spare",
            "Same family as the default, so prompts behave alike",
        ],
        caution="About two and a half times the default's price, and not yet measured in this project's evaluations.",
    ),
    ModelOption(
        id="google/gemini-2.5-flash",
        label="Gemini 2.5 Flash",
        provider="Google",
        input_per_mtok=0.30,
        output_per_mtok=2.50,
        note="The fallback model: it answers when the chosen one fails.",
        strengths=[
            "A different provider, so an OpenAI outage does not take it down",
            "Large context, so long postings fit comfortably",
        ],
        caution="Output costs four times the default's. Not yet measured in this project's evaluations.",
    ),
    ModelOption(
        id="google/gemini-2.5-flash-lite",
        label="Gemini 2.5 Flash-Lite",
        provider="Google",
        input_per_mtok=0.10,
        output_per_mtok=0.40,
        note="The cheapest here - the economy model.",
        strengths=[
            "A third cheaper than the default on every token",
            "Fast first token",
        ],
        caution="The lightest model here. Fine for keeping someone working past 70% of their day; weaker on careful writing.",
    ),
    ModelOption(
        id="anthropic/claude-haiku-4.5",
        label="Claude Haiku 4.5",
        provider="Anthropic",
        input_per_mtok=1.00,
        output_per_mtok=5.00,
        note="The critic: a different family from the writer.",
        strengths=[
            "Checks drafts written by an OpenAI model, so it does not share its blind spots",
            "Careful about not inventing facts, which is what tailoring needs",
        ],
        caution="Output is about eight times the price of the default - right for the few critic calls, expensive for every answer.",
    ),
)

_BY_ID = {option.id: option for option in _CATALOGUE}

#: The closed list, for the operator page's economy-model choice.
MODEL_IDS: tuple[str, ...] = tuple(option.id for option in _CATALOGUE)


class RoleOut(Camel):
    """One job and the model doing it - read-only; changed in `.env` (rule 7)."""

    name: str
    label: str
    setting: str
    does: str
    model: str
    #: True when the setting is empty and the role uses the answer model.
    follows_answer: bool


class SettingsOut(Camel):
    chat_model: str
    grader_model: str
    temperature: float
    max_tokens: int
    session_budget_usd: float
    monthly_budget_usd: float
    tracing: bool
    models: list[ModelOption]
    #: True when the configured model is not one of those offered - set in
    #: `.env` by hand. The interface shows it rather than silently selecting
    #: something else.
    custom_model: bool
    #: Which model does which job (`core/roles.py`).
    roles: list[RoleOut]
    #: Whether this person may change anything here - the operator only.
    can_change: bool = False


class SettingsUpdate(Camel):
    chat_model: str | None = None
    grader_model: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    #: Bounded at both ends rather than left open. Below a few hundred tokens a
    #: tailored CV is cut off mid-sentence and looks like a bug rather than a
    #: setting; above a few thousand a single turn can eat a meaningful share of
    #: the session budget. The ceiling is a guard on the bill, not on the model.
    max_tokens: int | None = Field(default=None, ge=256, le=8_000)


def _current(request: Request) -> SettingsOut:
    settings = get_settings()
    return SettingsOut(
        can_change=is_operator(request),
        chat_model=settings.chat_model,
        grader_model=settings.grader_model,
        temperature=settings.temperature,
        max_tokens=settings.max_tokens,
        session_budget_usd=settings.session_budget_usd,
        monthly_budget_usd=settings.monthly_budget_usd,
        tracing=tracing_active(),
        models=list(_CATALOGUE),
        custom_model=settings.chat_model not in _BY_ID,
        roles=[
            RoleOut(
                name=role.name,
                label=role.label,
                setting=role.setting,
                does=role.does,
                model=model_for(role.name, settings),
                follows_answer=uses_answer_model(role.name, settings),
            )
            for role in ROLES
        ],
    )


@router.get("", response_model=SettingsOut)
def read_settings(request: Request) -> SettingsOut:
    """What the application is running with right now."""
    return _current(request)


@router.post("", response_model=SettingsOut, dependencies=[Depends(require_operator)])
def update_settings(payload: SettingsUpdate, request: Request) -> SettingsOut:
    """Change the model, the temperature or the answer length for this server."""
    changes: dict[str, str] = {}

    for field, variable in (("chat_model", "CC_MODEL"), ("grader_model", "CC_GRADER_MODEL")):
        chosen = getattr(payload, field)
        if chosen is None:
            continue
        if chosen not in _BY_ID:
            raise HTTPException(
                status_code=400,
                detail=f"'{chosen}' is not one of the models this build offers.",
            )
        changes[variable] = chosen

    if payload.temperature is not None:
        changes["CC_TEMPERATURE"] = str(payload.temperature)

    if payload.max_tokens is not None:
        changes["CC_MAX_TOKENS"] = str(payload.max_tokens)

    if not changes:
        return _current(request)

    os.environ.update(changes)
    # Settings are cached for the life of the process, so the change only takes
    # effect once that cache is dropped - the same reason the Streamlit version
    # of this screen cleared it.
    get_settings.cache_clear()

    log.info("settings changed", extra={"changed": sorted(changes)})
    return _current(request)
