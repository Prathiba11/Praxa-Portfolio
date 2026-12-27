"""An account's data as a whole: take it all away, or take it all home.

Two rights a person has under the GDPR, and the two things PRAXA could not do
until the capstone's ethics review named them (`docs/ethics.md`):

- **Erasure (Art. 17).** `erase_current_account` deletes every row the signed-in
  account owns, in every table, then the sign-in itself.
- **Portability (Art. 20).** `export_current_account` returns every row the
  account owns, as plain data.

Both work table by table over *every* `Owned` model rather than a list written
here, so a table added later is erased and exported without anyone remembering
to add it - and `tests/integration/test_account_data.py` fails if one is not.

The owner filter and row-level security apply as on every other query: these
functions can only ever see the current account's rows. The one step outside
them is removing the sign-in from Supabase's own user table, which the
application role cannot reach; it runs on a plain connection, for the current
account's id and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import LargeBinary, Table, delete, select, text
from sqlalchemy.exc import SQLAlchemyError

from career_copilot.core.config import get_settings
from career_copilot.core.logging import get_logger
from career_copilot.storage.db import get_engine, session_scope
from career_copilot.storage.models import Base, Owned
from career_copilot.storage.owner import LOCAL_OWNER, current_owner

__all__ = [
    "Erasure",
    "OwnedTable",
    "erase_current_account",
    "export_current_account",
    "owned_models",
]

log = get_logger(__name__)


@dataclass(frozen=True)
class OwnedTable:
    name: str
    model: type[Owned]
    table: Table


def owned_models() -> list[OwnedTable]:
    """Every table whose rows belong to an account, children before parents.

    `sorted_tables` lists a table after the tables it points at; reversed, a
    child (an interview answer) comes before its parent (the session), so each
    delete leaves nothing pointing at a missing row.
    """
    by_table: dict[str, OwnedTable] = {}
    for mapper in Base.registry.mappers:
        model = mapper.class_
        table = mapper.local_table
        if issubclass(model, Owned) and isinstance(table, Table):
            by_table[table.name] = OwnedTable(name=table.name, model=model, table=table)
    return [
        by_table[table.name]
        for table in reversed(Base.metadata.sorted_tables)
        if table.name in by_table
    ]


@dataclass(frozen=True)
class Erasure:
    #: Rows deleted, per table.
    rows: dict[str, int]
    #: Whether the sign-in itself was removed. False with sign-in off (there is
    #: no sign-in to remove) or when Supabase refused - the data is gone either way.
    sign_in_removed: bool


def erase_current_account() -> Erasure:
    """Delete everything the signed-in account owns, then its sign-in.

    One transaction for the data: either every row goes or none does. The
    sign-in is removed afterwards and separately, because it lives in
    Supabase's schema, not ours; if that step fails the data is already gone,
    the failure is logged, and the caller is told.
    """
    owner = current_owner()
    rows: dict[str, int] = {}
    with session_scope() as session:
        for owned in owned_models():
            result = session.execute(delete(owned.model).where(owned.model.owner_id == owner))
            rows[owned.name] = int(getattr(result, "rowcount", 0) or 0)
    log.info("account data erased", extra={"rows": sum(rows.values())})
    return Erasure(rows=rows, sign_in_removed=_remove_sign_in(owner))


def _remove_sign_in(owner: str) -> bool:
    """Remove the account from Supabase's user table. Only on Supabase."""
    if owner == LOCAL_OWNER or get_settings().storage_backend != "supabase":
        return False
    try:
        with get_engine().begin() as connection:
            result = connection.execute(
                text("DELETE FROM auth.users WHERE id = CAST(:owner AS uuid)"), {"owner": owner}
            )
    except SQLAlchemyError as exc:
        log.warning(
            "account data erased, but the sign-in could not be removed",
            extra={"error": type(exc).__name__},
        )
        return False
    return int(getattr(result, "rowcount", 0) or 0) == 1


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    return value


def export_current_account() -> dict[str, list[dict[str, Any]]]:
    """Every row the signed-in account owns, table by table, as plain values.

    Two kinds of column are left out: `owner_id`, which is the same on every
    row and is an internal id rather than the person's data, and binary
    columns - the search vectors of a CV's passages, which are numbers derived
    from the CV text that is exported beside them.
    """
    owner = current_owner()
    tables: dict[str, list[dict[str, Any]]] = {}
    with session_scope() as session:
        for owned in owned_models():
            keys = [
                column.key
                for column in owned.table.columns
                if column.key != "owner_id" and not isinstance(column.type, LargeBinary)
            ]
            # Mapped attributes, not table columns, so the session's owner
            # filter applies - and the owner named again, so this function
            # does not depend on that filter alone.
            statement = select(*(getattr(owned.model, key) for key in keys)).where(
                owned.model.owner_id == owner
            )
            tables[owned.name] = [
                {key: _plain(value) for key, value in zip(keys, row, strict=True)}
                for row in session.execute(statement).all()
            ]
    return tables
