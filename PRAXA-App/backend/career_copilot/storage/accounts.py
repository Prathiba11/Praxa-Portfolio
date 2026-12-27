"""Finding an account's owner id from its e-mail, for code run from a terminal.

A request knows its owner from the sign-in token. A script has no token, so it
is told whose data to work on with `--email`, and this looks the account up in
Supabase's own user table. Only on Supabase: the local database has no
accounts, only `LOCAL_OWNER`.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError
from career_copilot.storage.db import StorageError, get_engine
from career_copilot.storage.owner import LOCAL_OWNER

__all__ = ["owner_for_email", "owner_for_script"]


def owner_for_email(email: str) -> str:
    """The Supabase user id registered with `email`. Raises if there is none."""
    if get_settings().storage_backend != "supabase":
        raise ConfigError("accounts exist only on Supabase - this machine uses the local database")
    try:
        with get_engine().connect() as connection:
            row = connection.execute(
                text("SELECT id::text FROM auth.users WHERE lower(email) = lower(:email)"),
                {"email": email.strip()},
            ).first()
    except SQLAlchemyError as exc:
        raise StorageError(f"could not look the account up ({type(exc).__name__})") from None
    if row is None:
        raise ConfigError(f"no account is registered with {email.strip()!r}")
    return str(row[0])


def owner_for_script(email: str | None) -> str:
    """Whose data a script works on: the account named by `--email`, or the
    local owner on a machine with no Supabase database."""
    if email:
        return owner_for_email(email)
    if get_settings().storage_backend == "supabase":
        raise ConfigError("this database holds many accounts - say whose with --email")
    return LOCAL_OWNER
