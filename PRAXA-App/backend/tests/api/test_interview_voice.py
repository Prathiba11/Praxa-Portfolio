"""The spoken turn's route: who may get a token, and what it costs them.

Google is replaced by a recorder at `audio.live`'s own HTTP client (`_http`), and the
question generator by a stub, so the route, the owner check and the daily
allowance all run for real.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from career_copilot.api import auth
from career_copilot.api.app import create_app
from career_copilot.audio import live
from career_copilot.core.config import get_settings
from career_copilot.interview.questions import Question
from tests.api.test_auth import _PRIVATE_KEY, KID, PROJECT, _bearer, _jwk, _token

QUESTION = "Walk me through how you would harden a CAN gateway."
ADA = _bearer(_token(sub="user-ada", email="ada@example.com"))
GRACE = _bearer(_token(sub="user-grace", email="grace@example.com"))


@pytest.fixture()
def google(monkeypatch) -> list[dict]:
    calls: list[dict] = []

    def fake_post(url, *, headers, json, timeout):
        calls.append({"url": url, "json": json})
        response = httpx.Response(200, json={"name": f"auth_tokens/t{len(calls)}"})
        response.request = httpx.Request("POST", url)
        return response

    monkeypatch.setattr(live, "_http", lambda: SimpleNamespace(post=fake_post))
    return calls


@pytest.fixture()
def no_model(monkeypatch):
    from career_copilot.interview import session as session_module

    monkeypatch.setattr(
        session_module,
        "next_question",
        lambda *a, **k: Question(text=QUESTION, grounding="From the embedded pack."),
    )


@pytest.fixture()
def voice_app(api_settings, monkeypatch, google, no_model) -> Iterator[TestClient]:
    """Sign-in on (the allowance only applies to accounts), a key, two calls a day."""
    import jwt

    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test_0123456789abcdef")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-not-a-real-key")
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "2")
    monkeypatch.setattr(auth, "_fetch_keys", lambda url: {KID: jwt.PyJWK(_jwk(_PRIVATE_KEY, KID))})
    get_settings.cache_clear()
    auth.clear_key_cache()
    with TestClient(create_app()) as client:
        yield client
    auth.clear_key_cache()
    get_settings.cache_clear()


def _start(client: TestClient, headers: dict[str, str]) -> str:
    response = client.post(
        "/api/interview/sessions",
        json={"profile": "embedded", "persona": "principal", "difficulty": "standard"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["sessionId"]


def _voice(client: TestClient, session_id: str, headers: dict[str, str]) -> httpx.Response:
    return client.post(
        f"/api/interview/sessions/{session_id}/voice", json={"question": QUESTION}, headers=headers
    )


def test_the_form_is_told_whether_voice_is_offered_and_what_it_must_say(voice_app):
    voice = voice_app.get("/api/interview/options", headers=ADA).json()["voice"]

    assert voice["available"] is True
    assert "Google" in voice["notice"]
    assert "Typing your answer always works" in voice["notice"]


def test_a_ticket_carries_a_token_and_the_locked_settings_but_no_key(voice_app, google):
    session_id = _start(voice_app, ADA)
    response = _voice(voice_app, session_id, ADA)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token"] == "auth_tokens/t1"
    assert body["voice"] == live.VOICES["principal"]
    assert body["apiVersion"] == "v1alpha"
    assert QUESTION in body["instruction"]
    assert "AIza-test-not-a-real-key" not in response.text
    assert len(google) == 1


def test_no_token_is_issued_for_another_accounts_interview(voice_app, google):
    session_id = _start(voice_app, ADA)

    assert _voice(voice_app, session_id, GRACE).status_code == 404
    assert google == []


def test_a_spoken_turn_counts_against_the_daily_allowance(voice_app, google):
    session_id = _start(voice_app, ADA)
    assert _voice(voice_app, session_id, ADA).status_code == 200
    assert _voice(voice_app, session_id, ADA).status_code == 200

    refused = _voice(voice_app, session_id, ADA)

    assert refused.status_code == 429
    assert refused.json()["code"] == "daily_limit"
    assert len(google) == 2  # the third was refused before Google was asked
    # Another account still has its own two.
    other = _start(voice_app, GRACE)
    assert _voice(voice_app, other, GRACE).status_code == 200


def test_without_a_key_the_page_is_told_to_offer_typing(voice_app, monkeypatch, google):
    session_id = _start(voice_app, ADA)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    assert (
        voice_app.get("/api/interview/options", headers=ADA).json()["voice"]["available"] is False
    )
    response = _voice(voice_app, session_id, ADA)
    assert response.status_code == 503
    assert "type your answer" in response.json()["message"]
    assert google == []


def test_an_oversized_question_is_refused_by_the_schema(voice_app, google):
    session_id = _start(voice_app, ADA)
    response = voice_app.post(
        f"/api/interview/sessions/{session_id}/voice",
        json={"question": "x" * 1501},
        headers=ADA,
    )
    assert response.status_code == 422
    assert google == []
