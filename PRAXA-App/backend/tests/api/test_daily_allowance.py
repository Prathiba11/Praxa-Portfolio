"""The free daily allowance per account (W28), and the database health check.

Open sign-up runs on the owner's OpenRouter key, so the allowance is the first
of three layers between a stranger and her money. It is enforced at the one
door every model call goes through (`core.llm`), so these tests go through
that door with a scripted client rather than calling the counter directly.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from career_copilot.api.errors import status_and_code
from career_copilot.core.config import get_settings
from career_copilot.core.errors import AllowanceExceededError
from career_copilot.core.llm import chat
from career_copilot.core.session import use_session
from career_copilot.core.usage import new_session_id
from career_copilot.storage import allowance
from career_copilot.storage.db import init_db
from career_copilot.storage.owner import acting_as

ADA = "11111111-aaaa-4aaa-8aaa-111111111111"
GRACE = "22222222-bbbb-4bbb-8bbb-222222222222"
PROMPT = [{"role": "user", "content": "hello"}]


@pytest.fixture()
def accounts(isolated_settings, monkeypatch):
    """Sign-in on, an allowance of three calls, and a model that always answers."""
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "3")
    get_settings.cache_clear()
    init_db()
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok", tool_calls=None), finish_reason="stop"
            )
        ],
        model="test/model",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, cost=0.001),
        id="gen-1",
    )
    client = MagicMock()
    client.chat.completions.create.return_value = response
    with patch("career_copilot.core.llm.get_client", return_value=client):
        yield client


def _ask(owner: str) -> None:
    with acting_as(owner), use_session(new_session_id()):
        chat(PROMPT)


def test_each_call_is_counted_for_its_account(accounts):
    _ask(ADA)
    _ask(ADA)
    with acting_as(ADA):
        today = allowance.today()
    assert (today.used, today.limit, today.left) == (2, 3, 1)
    with acting_as(GRACE):
        assert allowance.today().used == 0


def test_a_used_up_allowance_refuses_before_any_request_goes_out(accounts):
    for _ in range(3):
        _ask(ADA)
    sent = accounts.chat.completions.create.call_count

    with pytest.raises(AllowanceExceededError):
        _ask(ADA)

    assert accounts.chat.completions.create.call_count == sent
    # Another account is not affected.
    _ask(GRACE)


def test_running_out_reads_as_come_back_tomorrow_not_as_a_failure(accounts):
    status, code = status_and_code(AllowanceExceededError("used up"))
    assert (status, code) == (429, "daily_limit")
    assert "resets at midnight" in AllowanceExceededError.user_message


def test_with_sign_in_off_there_is_no_allowance(isolated_settings, monkeypatch):
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "1")
    get_settings.cache_clear()
    allowance.check()
    allowance.count()
    allowance.check()  # still nothing to refuse: one local user, their own machine


def test_the_usage_endpoint_reports_the_allowance(client):
    body = client.get("/api/usage").json()
    # The API suite runs with sign-in off.
    assert body["dailyAllowance"] is False
    assert body["dailyCallsLimit"] == get_settings().daily_model_calls


def test_the_database_health_check_answers(client):
    from career_copilot.api.routes import health

    health._last_check = None
    response = client.get("/api/health/database")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "backend": "sqlite"}


def test_the_database_health_check_does_not_hammer_the_database(client, monkeypatch):
    from career_copilot.api.routes import health

    health._last_check = None
    calls: list[int] = []
    monkeypatch.setattr(health, "_database_answers", lambda: calls.append(1) or True)
    for _ in range(5):
        client.get("/api/health/database")
    assert calls == [1]
