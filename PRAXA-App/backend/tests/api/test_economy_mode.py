"""Economy mode, the operator's limits and the fallback model.

Economy mode is the step before the daily allowance runs out: from a share of
the day's calls, an account's calls go to a cheaper model instead of stopping.
It is applied at the one door every model call goes through (`core.llm`), so
these tests go through that door with a scripted client and read which model
each request named - the only thing that matters about it.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError, LLMError
from career_copilot.core.llm import chat, collect_stream, stream_chat
from career_copilot.core.session import use_session
from career_copilot.core.usage import new_session_id
from career_copilot.storage import allowance, limits
from career_copilot.storage.db import init_db
from career_copilot.storage.owner import acting_as

ADA = "11111111-aaaa-4aaa-8aaa-111111111111"
PROMPT = [{"role": "user", "content": "hello"}]
ECONOMY = "google/gemini-2.5-flash-lite"


def _response() -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop"
            )
        ],
        model="test/model",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, cost=0.001),
        id="gen-1",
    )


@pytest.fixture()
def metered(isolated_settings, monkeypatch):
    """Sign-in on, ten calls a day, economy once 70% - seven calls - are used."""
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("CC_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "10")
    monkeypatch.setenv("CC_ECONOMY_AT_PERCENT", "70")
    monkeypatch.setenv("CC_ECONOMY_MODEL", ECONOMY)
    monkeypatch.setenv("CC_FALLBACK_MODEL", "")
    get_settings.cache_clear()
    init_db()
    client = MagicMock()
    client.chat.completions.create.return_value = _response()
    with patch("career_copilot.core.llm.get_client", return_value=client):
        yield client


def _models(client: MagicMock) -> list[str]:
    return [call.kwargs["model"] for call in client.chat.completions.create.call_args_list]


def _ask(times: int = 1, *, operation: str = "chat", model: str | None = None) -> None:
    with acting_as(ADA), use_session(new_session_id()):
        for _ in range(times):
            chat(PROMPT, operation=operation, model=model)


# ------------------------------------------------------------- the threshold


def test_the_threshold_is_a_share_of_the_day_rounded_up():
    assert limits.Limits(10, 70, ECONOMY).economy_from == 7
    assert limits.Limits(3, 70, ECONOMY).economy_from == 3
    assert limits.Limits(150, 70, ECONOMY).economy_from == 105


def test_economy_mode_can_be_switched_off():
    assert limits.Limits(10, 100, ECONOMY).economy_from is None
    assert limits.Limits(10, 70, "").economy_from is None


def test_calls_before_the_threshold_use_the_chosen_model_and_after_it_the_cheaper_one(metered):
    """Seven of ten calls used is 70%: the eighth call is the first cheap one."""
    _ask(9)
    models = _models(metered)
    assert models[:7] == ["openai/gpt-4o-mini"] * 7
    assert models[7:] == [ECONOMY, ECONOMY]


def test_the_usage_record_reports_economy_mode(metered):
    _ask(7)
    with acting_as(ADA):
        today = allowance.today()
    assert today.in_economy
    assert today.economy_from == 7


def test_the_critic_keeps_its_model_in_economy_mode(metered):
    """The critic's value is being a different model from the writer; stepping
    it down could make it the same model as a stepped-down writer."""
    _ask(7)
    _ask(operation="review_document", model="anthropic/claude-haiku-4.5")
    assert _models(metered)[-1] == "anthropic/claude-haiku-4.5"


def test_a_streamed_answer_steps_down_too(metered):
    metered.chat.completions.create.return_value = iter(
        [
            SimpleNamespace(
                id="gen-2",
                model=ECONOMY,
                usage=None,
                choices=[
                    SimpleNamespace(
                        finish_reason="stop", delta=SimpleNamespace(content="hi", tool_calls=None)
                    )
                ],
            )
        ]
    )
    with acting_as(ADA), use_session(new_session_id()):
        for _ in range(7):
            # Counted calls, so the stream below is past the threshold.
            allowance.count(0.0)
        collect_stream(stream_chat(PROMPT))
    assert _models(metered)[-1] == ECONOMY


def test_an_operator_run_neither_counts_nor_steps_down(metered):
    """An evaluation measures named models and makes more calls than a day allows."""
    with acting_as(ADA), use_session(new_session_id()), allowance.operator_run():
        for _ in range(15):
            chat(PROMPT)
    assert set(_models(metered)) == {"openai/gpt-4o-mini"}
    with acting_as(ADA):
        assert allowance.today().used == 0


def test_with_sign_in_off_nothing_steps_down(isolated_settings, monkeypatch):
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "1")
    monkeypatch.setenv("CC_ECONOMY_AT_PERCENT", "1")
    get_settings.cache_clear()
    assert allowance.check() is None
    assert allowance.step_down(allowance.check(), "openai/gpt-4o-mini", "chat") == (
        "openai/gpt-4o-mini"
    )


# ------------------------------------------------------- the operator's limits


def test_the_operators_limits_override_the_settings_and_can_be_reset(metered):
    assert limits.current().daily_model_calls == 10
    limits.save(daily_model_calls=4, economy_at_percent=50, economy_model=None)

    in_force = limits.current()
    assert (in_force.daily_model_calls, in_force.economy_at_percent) == (4, 50)
    assert in_force.economy_model == ECONOMY  # not overridden: the setting
    assert in_force.overridden == {"daily_model_calls", "economy_at_percent"}

    limits.save(daily_model_calls=None, economy_at_percent=None, economy_model=None)
    assert limits.current().daily_model_calls == 10
    assert limits.current().overridden == frozenset()


def test_a_lowered_allowance_applies_on_the_next_call(metered):
    limits.save(daily_model_calls=2, economy_at_percent=100, economy_model=None)
    _ask(2)
    from career_copilot.core.errors import AllowanceExceededError

    with pytest.raises(AllowanceExceededError):
        _ask()


# ------------------------------------------------------------ the fallback


def test_a_failed_model_is_tried_once_more_on_the_fallback(metered, monkeypatch):
    monkeypatch.setenv("CC_FALLBACK_MODEL", ECONOMY)
    get_settings.cache_clear()
    metered.chat.completions.create.side_effect = None
    calls: list[str] = []

    def create(**kwargs):
        calls.append(kwargs["model"])
        if len(calls) == 1:
            from openai import APIConnectionError

            raise APIConnectionError(request=MagicMock())
        return _response()

    metered.chat.completions.create.side_effect = create
    _ask()
    assert calls == ["openai/gpt-4o-mini", ECONOMY]


def test_without_a_fallback_the_failure_is_the_answer(metered):
    from openai import APIConnectionError

    metered.chat.completions.create.side_effect = APIConnectionError(request=MagicMock())
    with pytest.raises(LLMError):
        _ask()
    assert metered.chat.completions.create.call_count == 1


def test_a_bad_key_is_not_retried_on_another_model(metered, monkeypatch):
    """A rejected key fails the same way on every model."""
    from openai import AuthenticationError

    monkeypatch.setenv("CC_FALLBACK_MODEL", ECONOMY)
    get_settings.cache_clear()
    metered.chat.completions.create.side_effect = AuthenticationError(
        "bad key", response=MagicMock(status_code=401), body=None
    )
    with pytest.raises(ConfigError):
        _ask()
    assert metered.chat.completions.create.call_count == 1


def test_a_measurement_never_falls_back(metered, monkeypatch):
    from openai import APIConnectionError

    monkeypatch.setenv("CC_FALLBACK_MODEL", ECONOMY)
    get_settings.cache_clear()
    metered.chat.completions.create.side_effect = APIConnectionError(request=MagicMock())
    with (
        pytest.raises(LLMError),
        acting_as(ADA),
        use_session(new_session_id()),
        allowance.operator_run(),
    ):
        chat(PROMPT)
    assert metered.chat.completions.create.call_count == 1


def test_the_operators_calls_are_counted_but_never_refused_or_stepped_down(metered):
    import contextvars

    def operator_work() -> None:
        allowance.set_unlimited()
        _ask(12)

    contextvars.copy_context().run(operator_work)
    assert set(_models(metered)) == {"openai/gpt-4o-mini"}
    with acting_as(ADA):
        assert allowance.today().used == 12
