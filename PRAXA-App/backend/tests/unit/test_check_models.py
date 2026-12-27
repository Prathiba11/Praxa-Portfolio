"""`scripts/check_models.py`: does every model answer?

The script exists because a wrong model id fails silently in the features that
fail open. It must therefore never report a *right* id as broken - which it
did once accounts existed: it called the model with nobody signed in, the call
was refused before it left the machine, and every model read "FAILED - no
signed-in user". These tests run it the way it runs for real, with sign-in on.
"""

from __future__ import annotations

import pytest

from career_copilot.api.routes.settings import MODEL_IDS
from career_copilot.core.config import get_settings
from career_copilot.core.errors import LLMError
from career_copilot.core.llm_types import ChatResult
from career_copilot.storage import allowance
from career_copilot.storage.db import init_db
from career_copilot.storage.owner import current_owner
from scripts import check_models


@pytest.fixture()
def signed_in(isolated_settings, monkeypatch):
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("CC_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "1")
    get_settings.cache_clear()
    init_db()


def _answering(asked: list[tuple[str, str, bool, int]]):
    def fake_chat(_messages, *, model, max_tokens, **_kwargs):
        asked.append((model, current_owner(), allowance.keeps_model("check_models"), max_tokens))
        return ChatResult(
            content="ok",
            model=model,
            finish_reason="stop",
            prompt_tokens=1,
            completion_tokens=1,
            latency_ms=1.0,
        )

    return fake_chat


def test_every_offered_model_is_checked_as_an_account_and_unswapped(signed_in, monkeypatch):
    asked: list[tuple[str, str, bool, int]] = []
    monkeypatch.setattr(check_models, "chat", _answering(asked))
    monkeypatch.setattr("sys.argv", ["check_models.py"])

    assert check_models.main() == 0

    models = {model for model, _owner, _keeps, _tokens in asked}
    assert set(MODEL_IDS) <= models
    # Run as the local owner, inside an operator run: never refused by the
    # allowance of one call, never swapped for the economy model.
    assert all(owner == "local" and keeps for _model, owner, keeps, _tokens in asked)
    assert all(tokens > 1 for *_rest, tokens in asked)


def test_a_model_that_fails_is_reported_with_the_reason(signed_in, monkeypatch, capsys):
    def failing(_messages, *, model, **_kwargs):
        if model == "anthropic/claude-haiku-4.5":
            raise LLMError("invalid request: HTTP 404")
        return ChatResult(
            content="ok",
            model=model,
            finish_reason="stop",
            prompt_tokens=1,
            completion_tokens=1,
            latency_ms=1.0,
        )

    monkeypatch.setattr(check_models, "chat", failing)
    monkeypatch.setattr("sys.argv", ["check_models.py"])

    assert check_models.main() == 1
    out = capsys.readouterr().out
    assert "HTTP 404" in out
    assert "does not serve this model id" in out


def test_on_supabase_it_asks_whose_account_to_run_as(signed_in, monkeypatch, capsys):
    monkeypatch.setenv("CC_STORAGE", "supabase")
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://user:pw@localhost:5432/db")
    get_settings.cache_clear()
    monkeypatch.setattr("sys.argv", ["check_models.py"])

    assert check_models.main() == 2
    assert "--email" in capsys.readouterr().out


def test_candidate_ids_can_be_checked_before_they_are_configured(signed_in, monkeypatch):
    asked: list[tuple[str, str, bool, int]] = []
    monkeypatch.setattr(check_models, "chat", _answering(asked))
    monkeypatch.setattr("sys.argv", ["check_models.py", "--try", "a/one", "b/two"])

    assert check_models.main() == 0
    assert [model for model, *_rest in asked] == ["a/one", "b/two"]
