"""The Supabase connection helpers, and the check script that uses them.

The property that matters most is negative: the database password never
appears in anything this code prints or raises.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from career_copilot.core.errors import ConfigError
from career_copilot.core.supabase import (
    database_password,
    is_direct_connection,
    redact,
    sqlalchemy_url,
)
from scripts import check_supabase

PASSWORD = "s3cret-Pass"
POOLER = f"postgresql://postgres.abc:{PASSWORD}@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"

# ------------------------------------------------------------- the driver


@pytest.mark.parametrize("scheme", ["postgresql://", "postgres://", "postgresql+psycopg://"])
def test_every_dashboard_form_gets_the_psycopg_driver(scheme):
    raw = POOLER.replace("postgresql://", scheme, 1)
    assert sqlalchemy_url(raw).startswith("postgresql+psycopg://postgres.abc:")


def test_surrounding_whitespace_from_a_paste_is_ignored():
    assert sqlalchemy_url(f"  {POOLER}\n").endswith("/postgres")


def test_the_dashboard_placeholder_is_named_rather_than_attempted():
    raw = POOLER.replace(PASSWORD, "[YOUR-PASSWORD]")
    with pytest.raises(ConfigError, match=r"\[YOUR-PASSWORD\]"):
        sqlalchemy_url(raw)


@pytest.mark.parametrize(
    "raw", ["", "   ", f"mysql://root:{PASSWORD}@localhost/db", "postgresql://localhost/db"]
)
def test_an_unusable_value_is_refused_without_echoing_it(raw):
    with pytest.raises(ConfigError) as excinfo:
        sqlalchemy_url(raw)
    assert PASSWORD not in str(excinfo.value)


def test_a_raw_at_sign_in_the_password_is_refused_before_any_driver_sees_it():
    """Found on the owner's machine on 1 October 2026: the driver split the URL
    at the password's @ and printed the rest as the host name - part of the
    password, in an error message, where no redaction could recognise it."""
    raw = "postgresql://postgres:abc@1@db.ref.supabase.co:5432/postgres"
    with pytest.raises(ConfigError, match="%40") as excinfo:
        sqlalchemy_url(raw)
    assert "abc" not in str(excinfo.value)
    assert "1@db" not in str(excinfo.value)


@pytest.mark.parametrize("password", ["p:ss/word", "pass#word", "pa?ss"])
def test_other_special_characters_reach_the_driver_intact(password):
    """SQLAlchemy splits at the last @, so these need no encoding - the check
    must not refuse a password that would in fact work."""
    raw = POOLER.replace(PASSWORD, password)
    assert sqlalchemy_url(raw).startswith("postgresql+psycopg://")
    assert database_password(raw) == password


def test_an_encoded_at_sign_is_accepted():
    raw = POOLER.replace(PASSWORD, "abc%401")
    assert sqlalchemy_url(raw).startswith("postgresql+psycopg://")


def test_the_direct_connection_host_is_recognised():
    assert is_direct_connection(
        f"postgresql://postgres:{PASSWORD}@db.ref.supabase.co:5432/postgres"
    )
    assert not is_direct_connection(POOLER)


# ------------------------------------------------------------- the password


def test_the_password_is_read_and_decoded():
    assert database_password(POOLER) == PASSWORD
    assert database_password(POOLER.replace(PASSWORD, "p%40ss")) == "p@ss"
    assert database_password("postgresql://host/db") == ""


def test_redaction_removes_both_the_plain_and_the_encoded_form():
    raw = POOLER.replace(PASSWORD, "p%40ss")
    message = "auth failed for p@ss (sent as p%40ss)"
    assert redact(message, raw) == "auth failed for *** (sent as ***)"


def test_text_without_the_password_is_untouched():
    assert redact("connection refused", POOLER) == "connection refused"


# ----------------------------------------------------------- the check script


class _FakeClient:
    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def get(self, *_: object, **__: object) -> httpx.Response:
        return self._response


def test_the_api_check_reads_the_auth_settings(monkeypatch, capsys):
    body = {"external": {"email": True}, "disable_signup": False, "mailer_autoconfirm": False}
    response = httpx.Response(200, json=body)
    monkeypatch.setattr(check_supabase, "build_client", lambda *_a, **_k: _FakeClient(response))

    assert check_supabase._check_api("https://x.supabase.co", "sb_publishable_x")

    printed = capsys.readouterr().out
    assert "email sign-in enabled:      yes" in printed
    assert "email confirmation needed:  yes" in printed


def test_a_wrong_key_is_a_failure_not_a_crash(monkeypatch, capsys):
    response = httpx.Response(401, json={"message": "Invalid API key"})
    monkeypatch.setattr(check_supabase, "build_client", lambda *_a, **_k: _FakeClient(response))

    assert not check_supabase._check_api("https://x.supabase.co", "wrong")
    assert "HTTP 401" in capsys.readouterr().out


def test_a_failed_connection_never_prints_the_password(monkeypatch, capsys):
    def refuse(*_: object, **__: object) -> None:
        raise OperationalError("connect", {}, Exception(f"password {PASSWORD} rejected"))

    monkeypatch.setattr(check_supabase, "create_engine", refuse)

    assert not check_supabase._check_database(POOLER)

    printed = capsys.readouterr().out
    assert "FAILED" in printed
    assert PASSWORD not in printed


def test_a_malformed_url_is_reported_without_connecting(monkeypatch, capsys):
    def must_not_connect(*_: object, **__: object) -> None:
        raise AssertionError("the driver must not be reached")

    monkeypatch.setattr(check_supabase, "create_engine", must_not_connect)

    assert not check_supabase._check_database(
        "postgresql://postgres:abc@1@db.ref.supabase.co/postgres"
    )

    printed = capsys.readouterr().out
    assert "%40" in printed
    assert "abc" not in printed


def test_the_direct_connection_is_named_without_connecting(monkeypatch, capsys):
    def must_not_connect(*_: object, **__: object) -> None:
        raise AssertionError("the driver must not be reached")

    monkeypatch.setattr(check_supabase, "create_engine", must_not_connect)
    direct = f"postgresql://postgres:{PASSWORD}@db.ref.supabase.co:5432/postgres"

    assert not check_supabase._check_database(direct)

    printed = capsys.readouterr().out
    assert "Session pooler" in printed
    assert PASSWORD not in printed


def test_the_settings_check_names_what_is_missing_and_never_a_value(capsys):
    assert not check_supabase._check_settings("https://x.supabase.co", "", POOLER)

    printed = capsys.readouterr().out
    assert "SUPABASE_PUBLISHABLE_KEY   MISSING" in printed
    assert PASSWORD not in printed
    assert "x.supabase.co" not in printed


def test_the_signing_key_check_accepts_an_es256_project(monkeypatch, capsys):
    response = httpx.Response(200, json={"keys": [{"kid": "k1", "alg": "ES256", "kty": "EC"}]})
    monkeypatch.setattr(check_supabase, "build_client", lambda *_a, **_k: _FakeClient(response))

    assert check_supabase._check_signing_keys("https://x.supabase.co")
    assert "1 key(s): ES256" in capsys.readouterr().out


def test_a_legacy_shared_secret_project_is_named(monkeypatch, capsys):
    """A project with only HS256 signing publishes no public keys - and every
    sign-in would be refused by `api.auth`."""
    response = httpx.Response(200, json={"keys": []})
    monkeypatch.setattr(check_supabase, "build_client", lambda *_a, **_k: _FakeClient(response))

    assert not check_supabase._check_signing_keys("https://x.supabase.co")
    assert "JWT Keys" in capsys.readouterr().out
