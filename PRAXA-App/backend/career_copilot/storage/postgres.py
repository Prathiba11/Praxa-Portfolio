"""Supabase Postgres: the tables, and the database's own check on who owns a row.

`storage.db` already adds "owner = the signed-in user" to every query. This
module makes the database enforce the same rule independently, so a query
that slipped past the application - a bug, a new repository function that
forgot the mixin - still cannot read or change another account's rows.

**How.** The tables live in their own schema, `praxa`, and every one has
row-level security switched on with a single policy: a row is visible and
writable only when its `owner_id` equals the transaction's `praxa.owner_id`
setting. The application never queries as the account it connects with -
Supabase's `postgres` role skips row-level security - but switches, at the
start of every transaction, to `praxa_app`: a role that cannot log in, cannot
skip row-level security, and may only read and write these tables. Both the
role switch and the owner setting are `LOCAL`, so they end with the
transaction and cannot leak into the next request that reuses the connection.

With no owner set, `current_setting(..., true)` is NULL, nothing equals NULL,
and every table looks empty: the default is no data, not all of it.

**Why a separate schema.** Supabase publishes the `public` schema through its
REST API to anyone holding the publishable key - which every visitor's browser
has. A schema that is not in that list is not reachable that way at all, and
`praxa_app` is the only role granted anything in it.

`prepare` is idempotent and runs at start-up. It creates; it never drops a
table or alters a column - a change of shape is a migration, written on purpose.
"""

from __future__ import annotations

from sqlalchemy import Connection, Engine, Table, text

from career_copilot.core.logging import get_logger
from career_copilot.storage.models import Base, Owned

__all__ = [
    "APP_ROLE",
    "OWNER_SETTING",
    "READ_ONLY_TABLES",
    "SCHEMA",
    "begin_as_owner",
    "owned_tables",
    "prepare",
]

log = get_logger(__name__)

SCHEMA = "praxa"
APP_ROLE = "praxa_app"
OWNER_SETTING = "praxa.owner_id"
_POLICY = "owner_only"

#: Tables the application role may read but never change (`OperatorLimits`).
READ_ONLY_TABLES = ("operator_limits",)
_READ_ONLY_POLICY = "read_only"


def owned_tables() -> list[str]:
    """Every table whose rows belong to an account - all of them, today."""
    names = [
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if issubclass(mapper.class_, Owned) and isinstance(mapper.local_table, Table)
    ]
    return sorted(names)


def _role_exists(connection: Connection) -> bool:
    return bool(
        connection.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE}
        ).first()
    )


def _policy_exists(connection: Connection, table: str, policy: str = _POLICY) -> bool:
    return bool(
        connection.execute(
            text(
                "SELECT 1 FROM pg_policies WHERE schemaname = :s AND tablename = :t "
                "AND policyname = :p"
            ),
            {"s": SCHEMA, "t": table, "p": policy},
        ).first()
    )


def prepare(engine: Engine) -> None:
    """Create the schema, the role, the tables and the policies if missing."""
    with engine.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        if not _role_exists(connection):
            connection.execute(text(f"CREATE ROLE {APP_ROLE} NOLOGIN NOINHERIT NOBYPASSRLS"))
        # The connecting role must be able to switch to the app role. Granting
        # an existing membership again is harmless.
        connection.execute(text(f"GRANT {APP_ROLE} TO CURRENT_USER"))

        Base.metadata.create_all(connection)

        connection.execute(text(f"REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC"))
        connection.execute(text(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {APP_ROLE}"))
        connection.execute(
            text(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {SCHEMA} TO {APP_ROLE}"
            )
        )
        connection.execute(
            text(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {SCHEMA} TO {APP_ROLE}")
        )

        # The operator's limits: every account's calls read them, only the
        # operator route writes them, and it writes on a plain connection. Two
        # locks on the application role: no write privilege, and row-level
        # security with a read-only policy.
        for table in READ_ONLY_TABLES:
            qualified = f"{SCHEMA}.{table}"
            connection.execute(
                text(f"REVOKE INSERT, UPDATE, DELETE ON {qualified} FROM {APP_ROLE}")
            )
            connection.execute(text(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY"))
            if not _policy_exists(connection, table, _READ_ONLY_POLICY):
                connection.execute(
                    text(
                        f"CREATE POLICY {_READ_ONLY_POLICY} ON {qualified} FOR SELECT "
                        f"TO {APP_ROLE} USING (true)"
                    )
                )

        rule = f"owner_id = current_setting('{OWNER_SETTING}', true)"
        for table in owned_tables():
            qualified = f"{SCHEMA}.{table}"
            connection.execute(text(f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY"))
            if not _policy_exists(connection, table):
                connection.execute(
                    text(
                        f"CREATE POLICY {_POLICY} ON {qualified} FOR ALL TO {APP_ROLE} "
                        f"USING ({rule}) WITH CHECK ({rule})"
                    )
                )
    log.info("supabase tables ready", extra={"schema": SCHEMA, "tables": len(owned_tables())})


def begin_as_owner(connection: Connection, owner_id: str) -> None:
    """Run the rest of this transaction as `praxa_app`, on `owner_id`'s rows only."""
    connection.execute(text(f"SET LOCAL ROLE {APP_ROLE}"))
    connection.execute(
        text("SELECT set_config(:name, :owner, true)"),
        {"name": OWNER_SETTING, "owner": owner_id},
    )


#: The probe rows' owners. Not UUIDs, so they can never be a real account.
_PROBE_A = "praxa-self-test-a"
_PROBE_B = "praxa-self-test-b"


def self_test(engine: Engine) -> list[tuple[str, str]]:
    """Check, on the live database, that row-level security holds.

    Returns one `(check, result)` pair per check, where the result starts with
    "ok", "skipped" or "FAILED". Everything happens inside one transaction
    that is rolled back, so the probe row it writes never exists for anyone
    else, not even for a moment.
    """
    results: list[tuple[str, str]] = []
    with engine.connect() as connection, connection.begin() as transaction:
        flags = connection.execute(
            text(
                "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND c.relkind = 'r'"
            ),
            {"schema": SCHEMA},
        ).all()
        enforced = {str(name) for name, on in flags if on}
        missing = sorted(set(owned_tables()) - enforced)
        results.append(
            (
                "row-level security on every table",
                f"ok ({len(enforced)} tables)" if not missing else f"FAILED - off on {missing}",
            )
        )

        role = connection.execute(
            text("SELECT rolcanlogin, rolbypassrls FROM pg_roles WHERE rolname = :r"),
            {"r": APP_ROLE},
        ).first()
        results.append(
            (
                f"{APP_ROLE} cannot log in or skip the check",
                "ok" if role is not None and not role[0] and not role[1] else "FAILED",
            )
        )

        # Erasing an account removes its sign-in from Supabase's user table
        # (`storage.account`); this is the right that step needs.
        can_delete = connection.execute(
            text(
                "SELECT CASE WHEN to_regclass('auth.users') IS NULL THEN NULL "
                "ELSE has_table_privilege('auth.users', 'DELETE') END"
            )
        ).scalar_one()
        results.append(
            (
                "an erased account's sign-in can be removed",
                "skipped - no auth.users table"
                if can_delete is None
                else "ok"
                if can_delete
                else "FAILED - erasing an account will delete its data but not its sign-in",
            )
        )

        facts = f"{SCHEMA}.memory_facts"
        begin_as_owner(connection, _PROBE_A)
        connection.execute(
            text(
                f"INSERT INTO {facts} (owner_id, fingerprint, category, text, origin, "
                "created_at, last_seen_at) VALUES (:owner, 'selftest00000000', 'other', "
                "'self-test row', 'stated', now(), now())"
            ),
            {"owner": _PROBE_A},
        )
        seen_by_owner: int = connection.execute(text(f"SELECT count(*) FROM {facts}")).scalar_one()
        connection.execute(
            text("SELECT set_config(:name, :owner, true)"),
            {"name": OWNER_SETTING, "owner": _PROBE_B},
        )
        seen_by_other: int = connection.execute(text(f"SELECT count(*) FROM {facts}")).scalar_one()
        results.append(
            (
                "one account cannot see another's row",
                "ok"
                if (seen_by_owner, seen_by_other) == (1, 0)
                else f"FAILED - owner saw {seen_by_owner}, the other account saw {seen_by_other}",
            )
        )
        transaction.rollback()
    return results
