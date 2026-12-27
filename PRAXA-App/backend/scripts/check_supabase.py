"""Prove that the Supabase settings in `.env` actually work.

    python scripts/check_supabase.py

Five checks, each printed as it happens, none of which prints a secret:

1. **Settings present.** Which of `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`
   and `SUPABASE_DB_URL` are set - by name, never by value.
2. **The API answers.** A request to the project's auth settings endpoint with
   the publishable key. A 200 means the URL and the key belong together; the
   reply also says whether email sign-up is switched on, which phase 1 needs.
3. **Sign-in tokens can be verified.** The project publishes the public keys
   (ES256 or RS256) that `api.auth` checks every sign-in token against.
4. **The database answers.** One connection through the session pooler, the
   Postgres version, and whether the `vector` extension (pgvector) is available
   to switch on.
5. **Each account sees only its own rows.** Creates PRAXA's tables if they are
   not there yet (the server would do the same at start-up), checks that
   row-level security is on for every one, then writes a probe row as one
   made-up account and reads as another - inside a transaction that is rolled
   back, so the probe never exists for anyone.

Apart from creating the tables, it changes nothing and costs nothing.
"""

from __future__ import annotations

import sys

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.api.auth import jwks_url
from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError
from career_copilot.core.logging import configure_logging
from career_copilot.core.supabase import is_direct_connection, redact, sqlalchemy_url
from career_copilot.jobs.base import build_client
from career_copilot.storage import postgres

_TIMEOUT_SECONDS = 15.0


def _say(line: str = "") -> None:
    print(line, flush=True)


def _check_settings(url: str, key: str, db_url: str) -> bool:
    _say("Settings in backend/.env")
    present = True
    for name, value in (
        ("SUPABASE_URL", url),
        ("SUPABASE_PUBLISHABLE_KEY", key),
        ("SUPABASE_DB_URL", db_url),
    ):
        state = "set" if value.strip() else "MISSING"
        present = present and bool(value.strip())
        _say(f"  {name:<26} {state}")
    _say()
    return present


def _check_api(url: str, key: str) -> bool:
    _say("Supabase API")
    endpoint = url.rstrip("/") + "/auth/v1/settings"
    try:
        with build_client(_TIMEOUT_SECONDS) as client:
            response = client.get(endpoint, headers={"apikey": key})
    except httpx.HTTPError as exc:
        _say(f"  FAILED - could not reach {url}: {type(exc).__name__}")
        _say()
        return False

    if response.status_code != 200:
        _say(f"  FAILED - HTTP {response.status_code}. Is the publishable key from this project?")
        _say()
        return False

    payload = response.json()
    email_on = bool(payload.get("external", {}).get("email"))
    signup_open = not payload.get("disable_signup", False)
    confirm = not payload.get("mailer_autoconfirm", False)
    _say("  ok - the URL and the publishable key belong together")
    _say(f"  email sign-in enabled:      {'yes' if email_on else 'NO - enable it'}")
    _say(f"  new sign-ups allowed:       {'yes' if signup_open else 'no'}")
    _say(f"  email confirmation needed:  {'yes' if confirm else 'no'}")
    _say()
    return True


def _check_signing_keys(url: str) -> bool:
    """The public keys the API verifies sign-in tokens with.

    `api.auth` accepts only asymmetric tokens (ES256, RS256), checked against
    these keys. A project still on the legacy shared-secret (HS256) signing
    would publish none, and every sign-in would be refused - better found
    here than at the first login.
    """
    _say("Sign-in signing keys")
    try:
        with build_client(_TIMEOUT_SECONDS) as client:
            response = client.get(jwks_url(url))
    except httpx.HTTPError as exc:
        _say(f"  FAILED - could not fetch the keys: {type(exc).__name__}")
        _say()
        return False
    usable = [
        key.get("alg")
        for key in (response.json().get("keys", []) if response.status_code == 200 else [])
        if key.get("alg") in ("ES256", "RS256")
    ]
    if not usable:
        _say("  FAILED - the project publishes no ES256/RS256 keys. In the dashboard:")
        _say("  Project Settings -> JWT Keys -> migrate to the new signing keys.")
        _say()
        return False
    _say(f"  ok - {len(usable)} key(s): {', '.join(sorted(set(usable)))}")
    _say()
    return True


def _check_database(raw_url: str) -> bool:
    _say("Database (session pooler)")
    try:
        url = sqlalchemy_url(raw_url)
    except CopilotError as exc:
        _say(f"  FAILED - {exc.detail}")
        _say()
        return False
    if is_direct_connection(raw_url):
        _say("  FAILED - this is the Direct connection string (host db.<project>.supabase.co),")
        _say("  which is IPv6-only on the free plan. Use Connect -> Session pooler instead:")
        _say("  its host ends in pooler.supabase.com and its user is postgres.<project>.")
        _say()
        return False
    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as connection:
            version = connection.execute(text("select version()")).scalar_one()
            vector = connection.execute(
                text(
                    "select default_version, installed_version "
                    "from pg_available_extensions where name = 'vector'"
                )
            ).first()
        engine.dispose()
    except SQLAlchemyError as exc:
        reason = redact(str(exc.__cause__ or exc).splitlines()[0], raw_url)
        _say(f"  FAILED - {reason}")
        _say("  Check the password, and that this is the Session pooler string (port 5432).")
        _say()
        return False

    _say("  ok - connected")
    _say(f"  {str(version).split(' on ')[0]}")
    if vector is None:
        _say("  pgvector: NOT available on this database")
    elif vector.installed_version:
        _say(f"  pgvector: installed ({vector.installed_version})")
    else:
        _say(
            f"  pgvector: available ({vector.default_version}), not switched on yet - phase 1 does that"
        )
    _say()
    return True


def _check_row_level_security(raw_url: str) -> bool:
    _say("Tables and row-level security")
    try:
        engine = create_engine(
            sqlalchemy_url(raw_url),
            execution_options={"schema_translate_map": {None: postgres.SCHEMA}},
        )
        postgres.prepare(engine)
        results = postgres.self_test(engine)
        engine.dispose()
    except (CopilotError, SQLAlchemyError) as exc:
        reason = redact(str(getattr(exc, "__cause__", None) or exc).splitlines()[0], raw_url)
        _say(f"  FAILED - {reason}")
        _say()
        return False
    for check, result in results:
        _say(f"  {result.split(' ')[0]:<7} {check}{_detail(result)}")
    _say()
    return not any(result.startswith("FAILED") for _check, result in results)


def _detail(result: str) -> str:
    _word, _space, rest = result.partition(" ")
    return f" {rest}" if rest else ""


def main() -> int:
    configure_logging(level="WARNING")
    try:
        settings = get_settings()
    except CopilotError as exc:
        _say(f"\nFAILED: {exc.user_message}\n  {exc.detail}")
        return 1

    url = settings.supabase_url
    key = settings.supabase_publishable_key
    db_url = settings.supabase_db_url.get_secret_value()

    _say()
    if not _check_settings(url, key, db_url):
        _say("Fill in the missing values in backend/.env, then run this again.\n")
        return 1

    api_ok = _check_api(url, key)
    keys_ok = _check_signing_keys(url)
    database_ok = _check_database(db_url)
    isolation_ok = database_ok and _check_row_level_security(db_url)

    if api_ok and keys_ok and database_ok and isolation_ok:
        _say("Supabase is connected.\n")
        return 0
    _say("Something above failed - the line marked FAILED says what.\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
