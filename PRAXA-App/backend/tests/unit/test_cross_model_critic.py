"""One model per role, and a critic that is not the writer's model.

A scripted client stands in for the provider and records which model each
call asked for, so these check the routing itself: each job reaches its own
model, the critic falls back to the writer's model when its own fails - and
says so - and a spending limit never triggers that fallback.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from career_copilot.agent.reviewer import review_document
from career_copilot.core.config import get_settings
from career_copilot.core.errors import BudgetExceededError, LLMError
from career_copilot.core.roles import ROLES, family, model_for
from career_copilot.core.session import use_session
from career_copilot.core.usage import new_session_id

WRITER = "openai/gpt-4o-mini"
CRITIC = "anthropic/claude-haiku-4.5"
REVIEW = json.dumps(
    {"verdict": "concerns", "invented": ["AWS certification"], "notes": "One claim."}
)


def _reply(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=None), finish_reason="stop"
            )
        ],
        model="x",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, cost=0.0001),
        id="g",
    )


@pytest.fixture()
def roles(isolated_settings, monkeypatch) -> Iterator[None]:
    monkeypatch.setenv("CC_MODEL", WRITER)
    monkeypatch.setenv("CC_WRITER_MODEL", "")
    monkeypatch.setenv("CC_CRITIC_MODEL", CRITIC)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(fail: set[str] | None = None) -> MagicMock:
    client = MagicMock()

    def create(**kwargs):
        if kwargs["model"] in (fail or set()):
            raise LLMError(f"{kwargs['model']} is not available")
        return _reply(REVIEW)

    client.chat.completions.create.side_effect = create
    return client


def _models_asked(client: MagicMock) -> list[str]:
    return [call.kwargs["model"] for call in client.chat.completions.create.call_args_list]


def _review() -> object:
    with use_session(new_session_id()):
        return review_document(source_cv="cv", posting="posting", draft="draft")


def test_an_empty_role_setting_means_the_answer_model(roles):
    assert model_for("writer") == WRITER
    assert model_for("scorer") == WRITER
    assert model_for("interviewer") == WRITER
    assert model_for("critic") == CRITIC


def test_the_shipped_critic_is_a_different_family_from_the_shipped_writer():
    """Read from the files, not from settings - a developer's `.env` may differ."""
    from pathlib import Path

    from career_copilot.core.roles import DEFAULT_CRITIC

    example = Path(__file__).resolve().parents[2] / ".env.example"
    shipped = dict(
        line.split("=", 1)
        for line in example.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    assert shipped["CC_MODEL"].strip()
    assert family(DEFAULT_CRITIC) != family(shipped["CC_MODEL"])


def test_the_critic_reviews_on_its_own_model_and_says_so(roles):
    client = _client()
    with patch("career_copilot.core.llm.get_client", return_value=client):
        review = _review()

    assert _models_asked(client) == [CRITIC]
    assert review.reviewed_by == CRITIC
    assert review.cross_model is True
    assert review.verdict == "concerns"


def test_when_the_critic_model_fails_the_writers_model_reviews_and_the_note_says_so(roles):
    client = _client(fail={CRITIC})
    with patch("career_copilot.core.llm.get_client", return_value=client):
        review = _review()

    assert _models_asked(client)[-1] == WRITER
    assert review.reviewed_by == WRITER
    assert review.cross_model is False
    assert review.ran
    assert "writer's own model" in review.notes


def test_when_both_fail_the_review_is_unavailable_not_ok(roles):
    client = _client(fail={CRITIC, WRITER})
    with patch("career_copilot.core.llm.get_client", return_value=client):
        review = _review()

    assert review.verdict == "unavailable"
    assert not review.ran


def test_a_spending_limit_is_not_retried_on_another_model(roles, monkeypatch):
    def refuse(_session_id):
        raise BudgetExceededError("monthly ceiling reached")

    monkeypatch.setattr("career_copilot.core.llm.check_budget", refuse)
    client = _client()
    with patch("career_copilot.core.llm.get_client", return_value=client):
        review = _review()

    assert _models_asked(client) == []
    assert review.verdict == "unavailable"
    assert "spending limit" in review.notes


def test_every_role_names_a_real_setting():
    settings_fields = {
        field.validation_alias for field in type(get_settings()).model_fields.values()
    }
    assert {role.setting for role in ROLES} <= settings_fields
