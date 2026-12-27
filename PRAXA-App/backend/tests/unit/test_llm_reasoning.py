"""The reasoning-effort option on `chat`, added for the parameter evaluation.

Two promises: an existing call sends exactly what it sent before (no
`reasoning` key), and a call that asks for an effort sends OpenRouter's
`reasoning.effort` and reports how many tokens went on thinking.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError
from career_copilot.core.llm import REASONING_EFFORTS, chat

SESSION = "test-session"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-ci-not-a-real-key")
    monkeypatch.setenv("CC_MODEL", "openai/gpt-4o-mini")
    monkeypatch.setenv("CC_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(usage: object) -> MagicMock:
    message = SimpleNamespace(content="Answer", tool_calls=None)
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        model="openai/gpt-5-mini",
        usage=usage,
        id="gen-1",
    )
    client = MagicMock()
    client.chat.completions.create.return_value = response
    return client


def test_an_ordinary_call_sends_no_reasoning_setting():
    client = _client(SimpleNamespace(prompt_tokens=10, completion_tokens=5))
    with patch("career_copilot.core.llm.get_client", return_value=client):
        result = chat([{"role": "user", "content": "hi"}], session_id=SESSION)

    sent = client.chat.completions.create.call_args.kwargs
    assert sent["extra_body"] == {"usage": {"include": True}}
    assert result.reasoning_tokens == 0


@pytest.mark.parametrize("effort", REASONING_EFFORTS)
def test_an_effort_is_sent_as_openrouter_reasoning(effort):
    client = _client(SimpleNamespace(prompt_tokens=10, completion_tokens=5))
    with patch("career_copilot.core.llm.get_client", return_value=client):
        chat([{"role": "user", "content": "hi"}], session_id=SESSION, reasoning_effort=effort)

    sent = client.chat.completions.create.call_args.kwargs
    assert sent["extra_body"] == {"usage": {"include": True}, "reasoning": {"effort": effort}}


def test_an_unknown_effort_is_refused_before_anything_is_sent():
    client = _client(SimpleNamespace(prompt_tokens=10, completion_tokens=5))
    with (
        patch("career_copilot.core.llm.get_client", return_value=client),
        pytest.raises(ConfigError),
    ):
        chat([{"role": "user", "content": "hi"}], session_id=SESSION, reasoning_effort="max")
    client.chat.completions.create.assert_not_called()


def test_reasoning_tokens_are_read_from_the_usage_details():
    usage = SimpleNamespace(
        prompt_tokens=10,
        completion_tokens=900,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=768),
    )
    with patch("career_copilot.core.llm.get_client", return_value=_client(usage)):
        result = chat([{"role": "user", "content": "hi"}], session_id=SESSION)

    assert result.reasoning_tokens == 768
    assert result.completion_tokens == 900


@pytest.mark.parametrize("reported", [None, "768", 7.5, True, MagicMock()])
def test_anything_but_a_plain_count_reads_as_zero(reported):
    usage = SimpleNamespace(
        prompt_tokens=10,
        completion_tokens=5,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=reported),
    )
    with patch("career_copilot.core.llm.get_client", return_value=_client(usage)):
        result = chat([{"role": "user", "content": "hi"}], session_id=SESSION)

    assert result.reasoning_tokens == 0
