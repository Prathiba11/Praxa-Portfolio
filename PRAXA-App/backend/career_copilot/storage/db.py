"""Database engine and sessions.

Two backends behind one SQLAlchemy layer. **SQLite** is a file on disk, for a
laptop with no Supabase project and for the test suite. **Supabase Postgres**
is the deployed database, chosen whenever SUPABASE_DB_URL is set
(`Settings.storage_backend`). The repositories above this module are the same
for both.

**Every session is scoped to one owner.** Two hooks on the session factory do
it, so no repository function has to remember:

- *Reading.* Every ORM query - select, update, delete, `session.get`, and the
  relationship loads behind them - gets `owner_id = <current owner>` added to
  every `Owned` table it touches.
- *Writing.* Every new row is stamped with the current owner; a row already
  stamped with someone else is refused, and so is changing a row's owner.

On Supabase a third check sits inside the database: each transaction runs as
the `praxa_app` role with the owner set, and row-level security filters on it
(`storage.postgres`). The first two catch mistakes in this code; the third
catches what they miss.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, event, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import (
    ORMExecuteState,
    Session,
    SessionTransaction,
    sessionmaker,
    with_loader_criteria,
)
from sqlalchemy.orm.attributes import get_history

from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError
from career_copilot.core.logging import get_logger
from career_copilot.core.supabase import sqlalchemy_url
from career_copilot.storage import postgres
from career_copilot.storage.models import Base, Owned
from career_copilot.storage.owner import LOCAL_OWNER, current_owner

__all__ = ["StorageError", "get_engine", "init_db", "reset_engine", "session_scope"]

log = get_logger(__name__)


class StorageError(CopilotError):
    user_message = "Your saved data could not be read or updated."


#: How long a statement waits for a lock before giving up, in milliseconds.
#: Five seconds is the sqlite3 default and it is not enough: a job sync writes
#: a hundred rows one transaction at a time.
_BUSY_TIMEOUT_MS = 15_000


#: Held while the engine is first built (W32). `lru_cache` does not stop two
#: threads that miss the cache together from both building one, and building
#: one creates the tables - on Postgres it also sets up row-level security. A
#: fresh page load sends several requests at once, so on a new database two
#: of them ran that setup side by side and one failed ("database is locked",
#: "table jobs already exists").
_ENGINE_LOCK = threading.Lock()


def get_engine() -> Engine:
    """The one engine, built once - by whichever request gets here first."""
    with _ENGINE_LOCK:
        return _build_engine()


@lru_cache(maxsize=1)
def _build_engine() -> Engine:
    settings = get_settings()
    if settings.storage_backend == "supabase":
        return _postgres_engine(settings.supabase_db_url.get_secret_value())
    return _sqlite_engine()


def _postgres_engine(raw_url: str) -> Engine:
    engine = create_engine(
        sqlalchemy_url(raw_url),
        future=True,
        # A pooled connection the pooler has closed is replaced instead of
        # failing the request that drew it.
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        # The models name no schema, so SQLite works unchanged; on Postgres
        # every table is in `praxa`, outside what Supabase's REST API exposes.
        execution_options={"schema_translate_map": {None: postgres.SCHEMA}},
    )
    try:
        postgres.prepare(engine)
    except SQLAlchemyError as exc:
        # The URL carries the password, and driver errors can quote it; the
        # exception type and the redacting check script say enough.
        raise StorageError(
            f"could not prepare the Supabase tables ({type(exc).__name__}) - "
            "run scripts/check_supabase.py"
        ) from None
    log.info("database ready", extra={"backend": "supabase"})
    return engine


def _sqlite_engine() -> Engine:
    settings = get_settings()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{settings.db_path}",
        future=True,
        # The API serves requests on a thread pool and runs job syncs through
        # `asyncio.to_thread`, so connections legitimately cross threads.
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _configure_connection(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()

        # SQLite ignores foreign keys unless told otherwise, per connection.
        # Without this, an application row can point at a job that does not
        # exist and nothing complains - the funnel counts drift and no error is
        # ever raised. An integration test caught exactly that.
        cursor.execute("PRAGMA foreign_keys=ON")

        # Write-ahead logging, so a reader is not blocked by a writer.
        #
        # This is a scar. In the default rollback-journal mode a write holds an
        # exclusive lock on the whole file, and a job sync writes one posting
        # per transaction in a background thread. The Jobs page polls the list
        # endpoint while that runs, the read collided with a write, SQLite
        # raised "database is locked", `session_scope` wrapped it as
        # StorageError, and StorageError is not in the API error mapping - so it
        # fell through to a bare HTTP 500. The page said "Could not load
        # postings" every time a fetch was in flight. WAL lets the read proceed
        # against the last committed snapshot instead.
        #
        # The wait is set first: switching to WAL takes a lock of its own, and
        # another process - a script run next to the server - may hold one.
        # Set after the switch, it could not help the switch itself.
        cursor.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA journal_mode=WAL")

        cursor.close()

    _add_owner_columns(engine)
    Base.metadata.create_all(engine)
    log.info("database ready", extra={"backend": "sqlite", "path": str(settings.db_path)})
    return engine


def _add_owner_columns(engine: Engine) -> None:
    """Give a database from before accounts existed its `owner_id` columns.

    `create_all` creates missing tables but never changes existing ones, so a
    file made by an earlier version would have no owner column and every query
    would fail. Each existing row is given to `LOCAL_OWNER` - on that machine
    it was always the one user's. The per-account unique constraints are not
    added to old files; with a single owner in them, the old global ones say
    the same thing.
    """
    inspector = inspect(engine)
    existing = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table in postgres.owned_tables():
            if table not in existing:
                continue
            columns = {column["name"] for column in inspector.get_columns(table)}
            if "owner_id" in columns:
                continue
            connection.execute(
                text(
                    f"ALTER TABLE {table} ADD COLUMN owner_id VARCHAR(64) NOT NULL "
                    f"DEFAULT '{LOCAL_OWNER}'"
                )
            )
            connection.execute(
                text(f"CREATE INDEX IF NOT EXISTS ix_{table}_owner_id ON {table} (owner_id)")
            )
            log.info("owner column added", extra={"table": table})


@lru_cache(maxsize=1)
def _session_factory() -> sessionmaker[Session]:
    factory = sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)
    event.listen(factory, "do_orm_execute", _only_the_owners_rows)
    event.listen(factory, "before_flush", _stamp_the_owner)
    event.listen(factory, "after_begin", _begin_as_owner)
    return factory


def _only_the_owners_rows(state: ORMExecuteState) -> None:
    """Add `owner_id = <current owner>` to every query on an owned table."""
    if not (state.is_select or state.is_update or state.is_delete):
        return
    owner = current_owner()
    state.statement = state.statement.options(
        with_loader_criteria(Owned, lambda cls: cls.owner_id == owner, include_aliases=True)
    )


def _stamp_the_owner(session: Session, _context: object, _instances: object) -> None:
    """Every new row is the current owner's; nobody's row changes hands."""
    owner = current_owner()
    for row in session.new:
        if not isinstance(row, Owned):
            continue
        if row.owner_id is None:
            row.owner_id = owner
        elif row.owner_id != owner:
            raise StorageError("refused to write a row that belongs to another account")
    for row in session.dirty:
        if isinstance(row, Owned) and get_history(row, "owner_id").has_changes():
            raise StorageError("refused to move a row to another account")


def _begin_as_owner(
    _session: Session, _transaction: SessionTransaction, connection: Connection
) -> None:
    """On Postgres, hand the transaction to row-level security."""
    if connection.dialect.name == "postgresql":
        postgres.begin_as_owner(connection, current_owner())


def init_db() -> None:
    """Create tables if they do not exist. Safe to call repeatedly."""
    get_engine()


def reset_engine() -> None:
    """Forget the cached engine and session factory.

    Both are lru_cached, which is right in the app and wrong in tests: without
    this, the second test in a run would quietly reuse the first one's database
    file. Public rather than a private reach-in, because tests are a real caller.
    """
    with _ENGINE_LOCK:
        _build_engine.cache_clear()
    _session_factory.cache_clear()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on any failure."""
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise StorageError(f"database error: {type(exc).__name__}: {exc}") from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
