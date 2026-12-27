"""Small, testable pieces for talking to Supabase.

Capstone phase 1 moves storage from SQLite and a local Chroma folder to
Supabase Postgres. This module holds the two things every caller needs before
that, and that are easy to get wrong in a way nobody notices:

- **The driver.** Supabase hands out `postgresql://...` connection strings.
  SQLAlchemy reads that scheme as "use psycopg2", which this project does not
  install. `sqlalchemy_url` rewrites it to `postgresql+psycopg://`, the
  maintained psycopg 3 driver, so the string can be pasted into `.env` exactly
  as the dashboard shows it.
- **The password in error messages.** A connection string carries the database
  password. A failed connection's error text can include parts of the string,
  and error text ends up in logs and on screen. `redact` takes the password out
  of any text before it is shown.

  Redaction alone was not enough. A password containing a raw `@` splits the
  string in the wrong place: the driver then reads the end of the password as
  part of the host name and prints it - `failed to resolve host '1@db...'` -
  where no exact-match redaction can recognise it. So `sqlalchemy_url` refuses
  such a string before any driver sees it, and says how to encode the `@`.
"""

from __future__ import annotations

from urllib.parse import quote

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

from career_copilot.core.errors import ConfigError

__all__ = ["database_password", "is_direct_connection", "redact", "sqlalchemy_url"]

_ACCEPTED_SCHEMES = ("postgresql://", "postgres://", "postgresql+psycopg://")
_DRIVER_SCHEME = "postgresql+psycopg://"
_UNREADABLE = (
    "SUPABASE_DB_URL could not be read - check that it is the whole Session pooler "
    "string, ending in /postgres"
)
_RAW_AT = (
    "SUPABASE_DB_URL has a raw @ inside the password, so the host cannot be found. "
    "Write each @ in the password as %40 - or reset the database password to letters "
    "and numbers only"
)


def _with_driver(value: str) -> str | None:
    scheme = next((prefix for prefix in _ACCEPTED_SCHEMES if value.startswith(prefix)), None)
    return None if scheme is None else _DRIVER_SCHEME + value[len(scheme) :]


def _parse(raw: str) -> URL | None:
    """The string as SQLAlchemy itself will read it, or None if it cannot.

    SQLAlchemy is the parser that matters - it is what hands the pieces to the
    driver - so every question about the string is answered by it rather than
    by a second parser that might split a password differently.
    """
    url = _with_driver(raw.strip())
    if url is None:
        return None
    try:
        return make_url(url)
    except (ArgumentError, ValueError):
        return None


def sqlalchemy_url(raw: str) -> str:
    """The connection string with the psycopg 3 driver named in its scheme.

    Raises `ConfigError` - without repeating the string, which holds the
    password - if it is empty, not a Postgres URL, still carries the
    dashboard's `[YOUR-PASSWORD]` placeholder, or cannot be split into user,
    password and host. That last check happens here, before any connection: a
    raw `@` in the password otherwise reaches the driver, which prints the end
    of the password as part of the host name.
    """
    value = raw.strip()
    if not value:
        raise ConfigError("SUPABASE_DB_URL is empty")
    if "[YOUR-PASSWORD]" in value:
        raise ConfigError(
            "SUPABASE_DB_URL still contains [YOUR-PASSWORD] - replace it, brackets included, "
            "with the database password"
        )
    url = _with_driver(value)
    if url is None:
        raise ConfigError("SUPABASE_DB_URL must start with postgresql://")
    parsed = _parse(value)
    if parsed is None:
        raise ConfigError(_UNREADABLE)
    if "@" in (parsed.host or ""):
        raise ConfigError(_RAW_AT)
    if not parsed.username or not parsed.password:
        raise ConfigError("SUPABASE_DB_URL has no user and password before the host")
    if not parsed.host:
        raise ConfigError(_UNREADABLE)
    return url


def is_direct_connection(raw: str) -> bool:
    """Whether this is the dashboard's "Direct connection" string.

    That host (`db.<project>.supabase.co`) is IPv6-only on the free plan; the
    session pooler (`*.pooler.supabase.com`) is the one that works everywhere.
    """
    parsed = _parse(raw)
    host = (parsed.host or "") if parsed else ""
    return host.startswith("db.") and host.endswith(".supabase.co")


def database_password(raw: str) -> str:
    """The password inside a connection string, decoded, or "" if it has none.

    Dashboards show special characters percent-encoded (`@` as `%40`), and a
    driver error may echo either form, so `redact` removes both.
    """
    parsed = _parse(raw)
    return (parsed.password or "") if parsed else ""


def redact(text: str, raw_url: str) -> str:
    """`text` with the connection string's password replaced by `***`."""
    password = database_password(raw_url)
    if not password:
        return text
    for secret in {password, quote(password, safe="")}:
        text = text.replace(secret, "***")
    return text
