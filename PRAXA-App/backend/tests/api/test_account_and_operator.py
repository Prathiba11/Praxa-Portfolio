"""The account routes, the operator routes, and who may change the settings.

Two kinds of test. With sign-in off (the `client` fixture) the routes do what
they say: export, erase, delete one job, clear the interview history. With
sign-in on, using real signed tokens as `test_auth.py` does, they check the
door: an ordinary account is refused the operator page and the settings that
apply to everyone, and the operator - named by e-mail in `CC_OPERATOR_EMAILS`
- is let in.
"""

from __future__ import annotations

from collections.abc import Iterator

import jwt
import pytest
from fastapi.testclient import TestClient

from career_copilot.api import auth
from career_copilot.api.app import create_app
from career_copilot.core.config import get_settings
from career_copilot.core.types import Profile
from career_copilot.storage import interviews
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage.db import init_db
from tests.api.test_auth import _PRIVATE_KEY, KID, PROJECT, _jwk, _token

OPERATOR = "owner@example.com"


# ------------------------------------------------------- sign-in off: the routes


def test_with_sign_in_off_the_local_user_is_the_operator(client):
    body = client.get("/api/account").json()
    assert body == {"email": None, "operator": True, "signInRequired": False}


def test_the_export_is_a_json_file_of_every_table(client):
    response = client.get("/api/account/export")
    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith('attachment; filename="praxa-data-')
    body = response.json()
    assert "jobs" in body["tables"] and "resumes" in body["tables"]


def test_erasing_needs_the_word_typed(client):
    assert client.request("DELETE", "/api/account").status_code == 422
    assert client.request("DELETE", "/api/account", json={"confirm": "yes"}).status_code == 422


def test_erasing_removes_the_data(client):
    init_db()
    jobs_repo.upsert_job(
        source="test",
        title="QA Engineer",
        company="Zeiss",
        description="Selenium.",
        profile=Profile.QA_TEST,
    )
    response = client.request("DELETE", "/api/account", json={"confirm": "DELETE"})
    assert response.status_code == 200
    assert response.json()["rowsDeleted"] >= 1
    assert jobs_repo.count_jobs() == 0


def test_one_job_can_be_deleted(client):
    init_db()
    job = jobs_repo.upsert_job(
        source="test",
        title="QA Engineer",
        company="Zeiss",
        description="Selenium.",
        profile=Profile.QA_TEST,
    )
    assert client.delete(f"/api/jobs/{job.id}").status_code == 204
    assert client.delete(f"/api/jobs/{job.id}").status_code == 404


def test_the_interview_history_can_be_cleared(client):
    init_db()
    interviews.start_session(profile=Profile.DEVOPS, persona="friendly", difficulty="standard")
    response = client.delete("/api/interview/sessions")
    assert response.status_code == 200
    assert response.json() == {"removed": 1}


def test_the_operator_page_reports_spending_and_limits(client):
    body = client.get("/api/operator/overview").json()
    assert body["limits"]["dailyModelCalls"] == get_settings().daily_model_calls
    assert body["registeredAccounts"] is None  # no Supabase here
    assert client.get("/api/operator/feedback").json()["votes"] == 0


def test_the_operator_can_change_the_limits_and_reset_them(client):
    response = client.put(
        "/api/operator/limits",
        json={"dailyModelCalls": 40, "economyAtPercent": 50, "economyModel": "openai/gpt-4o-mini"},
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["dailyModelCalls"], body["economyFromCalls"]) == (40, 20)
    assert body["overridden"] == ["daily_model_calls", "economy_at_percent", "economy_model"]

    reset = client.put("/api/operator/limits", json={}).json()
    assert reset["overridden"] == []


def test_the_economy_model_must_be_one_the_build_offers(client):
    response = client.put("/api/operator/limits", json={"economyModel": "made/up-model"})
    assert response.status_code == 400


def test_the_settings_say_the_local_user_may_change_them(client):
    assert client.get("/api/settings").json()["canChange"] is True


# ------------------------------------------------- sign-in on: who gets in


@pytest.fixture()
def signed_in(api_settings, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(auth, "_fetch_keys", lambda _url: {KID: jwt.PyJWK(_jwk(_PRIVATE_KEY, KID))})
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test_0123456789abcdef")
    monkeypatch.setenv("CC_OPERATOR_EMAILS", f"someone-else@example.com, {OPERATOR.upper()}")
    get_settings.cache_clear()
    auth.clear_key_cache()
    with TestClient(create_app()) as client:
        yield client
    auth.clear_key_cache()
    get_settings.cache_clear()


def _as(email: str, sub: str = "11111111-aaaa-4aaa-8aaa-111111111111") -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(sub=sub, email=email)}"}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/operator/overview", None),
        ("GET", "/api/operator/feedback", None),
        ("PUT", "/api/operator/limits", {"dailyModelCalls": 5000}),
        ("POST", "/api/settings", {"chatModel": "anthropic/claude-haiku-4.5"}),
    ],
)
def test_an_ordinary_account_is_refused_what_applies_to_everyone(signed_in, method, path, body):
    response = signed_in.request(method, path, json=body, headers=_as("ada@example.com"))
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


def test_the_operator_is_let_in_whatever_the_case_of_the_address(signed_in):
    headers = _as(OPERATOR)
    assert signed_in.get("/api/operator/overview", headers=headers).status_code == 200
    assert signed_in.get("/api/account", headers=headers).json()["operator"] is True


def test_an_ordinary_account_can_still_read_the_settings(signed_in):
    response = signed_in.get("/api/settings", headers=_as("ada@example.com"))
    assert response.status_code == 200
    assert response.json()["canChange"] is False


def test_without_a_sign_in_the_operator_page_is_a_401_not_a_403(signed_in):
    assert signed_in.get("/api/operator/overview").status_code == 401


def test_the_account_route_says_who_is_signed_in(signed_in):
    body = signed_in.get("/api/account", headers=_as("ada@example.com")).json()
    assert body == {"email": "ada@example.com", "operator": False, "signInRequired": True}


# ------------------------------------------- the operator has no daily limit


def test_the_operator_is_never_stopped_by_the_daily_allowance(signed_in, monkeypatch):
    from career_copilot.storage import allowance
    from career_copilot.storage.owner import acting_as

    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "1")
    get_settings.cache_clear()
    owner = "33333333-cccc-4ccc-8ccc-333333333333"
    with acting_as(owner):
        allowance._increment(allowance._today(), 0.0, 50)

    body = signed_in.get("/api/usage", headers=_as(OPERATOR, sub=owner)).json()
    assert body["dailyUnlimited"] is True
    assert body["dailyCallsUsed"] == 50
    assert body["inEconomy"] is False


def test_an_ordinary_account_still_has_its_allowance(signed_in, monkeypatch):
    from career_copilot.storage import allowance
    from career_copilot.storage.owner import acting_as

    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "1")
    get_settings.cache_clear()
    owner = "44444444-dddd-4ddd-8ddd-444444444444"
    with acting_as(owner):
        allowance._increment(allowance._today(), 0.0, 50)

    body = signed_in.get("/api/usage", headers=_as("ada@example.com", sub=owner)).json()
    assert body["dailyUnlimited"] is False
    assert body["dailyCallsUsed"] >= body["dailyCallsLimit"]


def test_the_exemption_lives_only_as_long_as_the_operators_request():
    """A context variable, set per request: it cannot leak into the next one."""
    import contextvars

    from career_copilot.storage import allowance

    def operator_request() -> bool:
        allowance.set_unlimited()
        return allowance.is_unlimited()

    assert contextvars.copy_context().run(operator_request) is True
    assert allowance.is_unlimited() is False
