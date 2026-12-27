"""The database's own check on who owns a row - row-level security on Postgres.

`tests/integration/test_per_user_data.py` proves the application keeps two
accounts apart. This file proves the database does it as well, on its own:
the tests below either go around the application entirely, with raw SQL, or
switch the application's owner filter off and show that Postgres still
returns nothing that is not yours.

**They need a Postgres server you can throw away**, named in
`CC_TEST_DATABASE_URL` as a superuser connection string. CI starts one; on a
laptop without one they are skipped. A Supabase address is refused outright:
the fixture drops and recreates the `praxa` schema, and that must never
happen to the real project.

The fixture also creates a login role that stands in for Supabase's
`postgres` - it may create roles and it skips row-level security, like the
real one - and the application connects as that role, so `prepare` is tested
with the same rights it has on Supabase, not with superuser rights.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import jwt
import psycopg
import pytest
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session as SqlSession

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError
from career_copilot.storage import accounts, interviews, memory, postgres
from career_copilot.storage import db as db_module
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage.models import (
    Application,
    Base,
    InterviewAnswer,
    InterviewSession,
    Job,
    MemoryFact,
    job_fingerprint,
)
from career_copilot.storage.owner import LOCAL_OWNER, acting_as

ADA = "11111111-aaaa-4aaa-8aaa-111111111111"
GRACE = "22222222-bbbb-4bbb-8bbb-222222222222"

_ADMIN = "praxa_admin_test"
_ADMIN_PASSWORD = "not-a-real-password-0123"

_URL = os.environ.get("CC_TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not _URL, reason="CC_TEST_DATABASE_URL names no throwaway Postgres server"
)


def _as_admin(url: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or "localhost"
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{_ADMIN}:{_ADMIN_PASSWORD}@{host}{port}"
    return urlunsplit(("postgresql", netloc, parts.path, parts.query, ""))


def _reset_server(url: str) -> None:
    """Drop everything a previous run left, and recreate the stand-in admin."""
    with psycopg.connect(url, autocommit=True) as connection:
        database = connection.execute("SELECT current_database()").fetchone()
        assert database is not None
        connection.execute(f"DROP SCHEMA IF EXISTS {postgres.SCHEMA} CASCADE")
        for role in (postgres.APP_ROLE, _ADMIN, "anon", "authenticated"):
            exists = connection.execute(
                "SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)
            ).fetchone()
            if exists:
                connection.execute(f"DROP OWNED BY {role} CASCADE")
                connection.execute(f"DROP ROLE {role}")
        connection.execute(
            f"CREATE ROLE {_ADMIN} LOGIN CREATEROLE BYPASSRLS PASSWORD '{_ADMIN_PASSWORD}'"
        )
        connection.execute(f'GRANT CREATE ON DATABASE "{database[0]}" TO {_ADMIN}')
        # Supabase's own API roles, so the test can show they get nothing.
        connection.execute("CREATE ROLE anon NOLOGIN")
        connection.execute("CREATE ROLE authenticated NOLOGIN")
        # And the corner of its user table that the scripts read.
        connection.execute("DROP SCHEMA IF EXISTS auth CASCADE")
        connection.execute("CREATE SCHEMA auth")
        connection.execute("CREATE TABLE auth.users (id uuid PRIMARY KEY, email text)")
        connection.execute(
            "INSERT INTO auth.users VALUES (%s, 'ada@example.com'), (%s, 'grace@example.com')",
            (ADA, GRACE),
        )
        connection.execute(f"GRANT USAGE ON SCHEMA auth TO {_ADMIN}")
        # Supabase's `postgres` role may delete from it too, which is how an
        # erased account's sign-in is removed (`storage.account`).
        connection.execute(f"GRANT SELECT, DELETE ON auth.users TO {_ADMIN}")


@pytest.fixture()
def supabase_like(isolated_settings, monkeypatch) -> Iterator[None]:
    if "supabase" in (urlsplit(_URL).hostname or ""):
        pytest.fail("CC_TEST_DATABASE_URL points at Supabase - these tests drop the schema")
    _reset_server(_URL)
    monkeypatch.setenv("CC_STORAGE", "supabase")
    monkeypatch.setenv("SUPABASE_DB_URL", _as_admin(_URL))
    get_settings.cache_clear()
    db_module.reset_engine()
    db_module.init_db()
    yield
    db_module.get_engine().dispose()
    db_module.reset_engine()
    get_settings.cache_clear()


def _seed() -> None:
    with acting_as(ADA):
        memory.remember("Ada wants remote work", category="other")
        jobs_repo.upsert_job(
            source="test", title="DevOps Engineer", company="Bosch", description="Kubernetes."
        )
    with acting_as(GRACE):
        memory.remember("Grace wants Stuttgart", category="location")


# ------------------------------------------------------------ the set-up


def test_prepare_can_run_again_on_a_ready_database(supabase_like):
    postgres.prepare(db_module.get_engine())
    postgres.prepare(db_module.get_engine())


def test_every_table_has_row_level_security_on(supabase_like):
    with db_module.get_engine().connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :schema AND c.relkind = 'r'"
            ),
            {"schema": postgres.SCHEMA},
        ).all()
    tables = {name: (enabled, forced) for name, enabled, forced in rows}
    assert set(tables) == set(postgres.owned_tables()) | set(postgres.READ_ONLY_TABLES)
    assert all(enabled and forced for enabled, forced in tables.values())


def test_the_app_role_can_neither_log_in_nor_skip_the_check(supabase_like):
    with db_module.get_engine().connect() as connection:
        row = connection.execute(
            text("SELECT rolcanlogin, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = :r"),
            {"r": postgres.APP_ROLE},
        ).one()
    assert tuple(row) == (False, False, False)


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_the_browser_roles_cannot_reach_the_tables(supabase_like, role):
    """Supabase's REST API runs as these roles, with the key every browser has."""
    _seed()
    with psycopg.connect(_URL) as connection:
        connection.execute(f"SET ROLE {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(f"SELECT * FROM {postgres.SCHEMA}.memory_facts")


# ------------------------------------------- through the application


def test_each_account_sees_only_its_own_rows(supabase_like):
    _seed()
    with acting_as(GRACE):
        assert [fact.text for fact in memory.list_facts()] == ["Grace wants Stuttgart"]
        assert jobs_repo.count_jobs() == 0
    with acting_as(ADA):
        assert [fact.text for fact in memory.list_facts()] == ["Ada wants remote work"]
        assert jobs_repo.count_jobs() == 1


def test_the_database_still_separates_accounts_with_the_app_filter_off(supabase_like, monkeypatch):
    """The second line on its own: no owner filter in the queries at all."""
    _seed()
    monkeypatch.setattr(db_module, "_only_the_owners_rows", lambda _state: None)
    db_module.reset_engine()

    with acting_as(GRACE):
        assert [fact.text for fact in memory.list_facts()] == ["Grace wants Stuttgart"]
        assert jobs_repo.search_jobs(include_unmatched=True) == []
        assert memory.clear() == 1
    with acting_as(ADA):
        assert memory.count() == 1


# ------------------------------------------------------- around the application


@contextmanager
def _raw(owner: str | None) -> Iterator[Connection]:
    """A connection as the app role, owner set (or not), no application code."""
    with db_module.get_engine().connect() as connection, connection.begin() as transaction:
        if owner is None:
            connection.execute(text(f"SET LOCAL ROLE {postgres.APP_ROLE}"))
        else:
            postgres.begin_as_owner(connection, owner)
        yield connection
        transaction.rollback()


_FACTS = f"{postgres.SCHEMA}.memory_facts"


def test_raw_sql_sees_only_the_owner_set_on_the_transaction(supabase_like):
    _seed()
    with _raw(GRACE) as connection:
        texts = connection.execute(text(f"SELECT text FROM {_FACTS}")).scalars().all()
    assert texts == ["Grace wants Stuttgart"]


def test_raw_sql_with_no_owner_set_sees_nothing(supabase_like):
    _seed()
    with _raw(None) as connection:
        count = connection.execute(text(f"SELECT count(*) FROM {_FACTS}")).scalar_one()
    assert count == 0


def test_raw_sql_cannot_change_or_delete_another_accounts_rows(supabase_like):
    _seed()
    with _raw(GRACE) as connection:
        updated = connection.execute(text(f"UPDATE {_FACTS} SET text = 'hijacked'"))
        deleted = connection.execute(text(f"DELETE FROM {_FACTS} WHERE text LIKE 'Ada%'"))
        assert (updated.rowcount, deleted.rowcount) == (1, 0)
    with acting_as(ADA):
        assert [fact.text for fact in memory.list_facts()] == ["Ada wants remote work"]


def test_raw_sql_cannot_write_a_row_for_another_account(supabase_like):
    with _raw(GRACE) as connection, pytest.raises(ProgrammingError, match="row-level security"):
        connection.execute(
            text(
                f"INSERT INTO {_FACTS} (owner_id, fingerprint, category, text, origin, "
                "created_at, last_seen_at) VALUES (:owner, 'ffffffffffffffff', 'other', "
                "'planted', 'stated', now(), now())"
            ),
            {"owner": ADA},
        )


def test_the_owner_setting_ends_with_the_transaction(supabase_like):
    """A pooled connection goes to the next request; it must not carry the
    last request's owner, or its role, with it."""
    _seed()
    with db_module.get_engine().connect() as connection:
        with connection.begin():
            postgres.begin_as_owner(connection, ADA)
        role = connection.execute(text("SELECT current_user")).scalar_one()
        owner = connection.execute(
            text("SELECT current_setting(:name, true)"), {"name": postgres.OWNER_SETTING}
        ).scalar_one()
    assert role == _ADMIN
    assert owner in (None, "")


# ------------------------------------------------ the live check in the script


def test_the_self_test_passes_on_a_prepared_database(supabase_like):
    results = postgres.self_test(db_module.get_engine())
    assert [result.split(" ")[0] for _check, result in results] == ["ok", "ok", "ok", "ok"]
    with acting_as("praxa-self-test-a"):
        assert memory.count() == 0  # the probe row was rolled back


def test_the_self_test_notices_a_table_without_row_level_security(supabase_like):
    with db_module.get_engine().begin() as connection:
        connection.execute(text(f"ALTER TABLE {_FACTS} DISABLE ROW LEVEL SECURITY"))
    results = dict(postgres.self_test(db_module.get_engine()))
    assert results["row-level security on every table"].startswith("FAILED")
    assert results["one account cannot see another's row"].startswith("FAILED")


def test_the_check_script_reports_isolation(supabase_like, capsys):
    from scripts import check_supabase

    assert check_supabase._check_row_level_security(_as_admin(_URL))
    out = capsys.readouterr().out
    assert "one account cannot see another's row" in out
    assert _ADMIN_PASSWORD not in out


# ------------------------------------------------ scripts that name an account


def test_an_email_finds_its_account(supabase_like):
    assert accounts.owner_for_email("Ada@Example.com") == ADA
    with pytest.raises(ConfigError, match="no account"):
        accounts.owner_for_email("nobody@example.com")


def test_a_script_on_supabase_must_say_whose_data(supabase_like):
    with pytest.raises(ConfigError, match="--email"):
        accounts.owner_for_script(None)
    assert accounts.owner_for_script("grace@example.com") == GRACE


def _old_local_file(path: Path) -> None:
    """A database file as the single-user version wrote it."""
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)
    natural = job_fingerprint("Bosch", "DevOps Engineer", "Stuttgart")
    with SqlSession(engine) as session:
        session.add(
            Job(
                owner_id=LOCAL_OWNER,
                id=natural,
                source="test",
                title="DevOps Engineer",
                company="Bosch",
                location="Stuttgart",
                description="Kubernetes.",
                fit_score=0.8,
                first_seen_at=now,
            )
        )
        session.add(Application(owner_id=LOCAL_OWNER, job_id=natural, status="applied"))
        session.add(
            InterviewSession(
                owner_id=LOCAL_OWNER,
                id="sess000000000001",
                profile="devops",
                persona="friendly",
                difficulty="standard",
                job_id=natural,
                started_at=now,
            )
        )
        session.add(
            InterviewAnswer(
                owner_id=LOCAL_OWNER,
                session_id="sess000000000001",
                position=1,
                question="Q",
                answer="A",
                is_probe=True,
                structure=4.0,
            )
        )
        session.add(
            MemoryFact(
                owner_id=LOCAL_OWNER,
                fingerprint="abcdef0123456789",
                category="location",
                text="Stays in Stuttgart",
                origin="stated",
            )
        )
        session.commit()
    engine.dispose()


def test_the_local_database_is_copied_into_one_account_once(supabase_like, tmp_path):
    from scripts import import_local_data

    source = tmp_path / "old.db"
    _old_local_file(source)

    assert import_local_data.main(["--email", "ada@example.com", "--from", str(source)]) == 0
    assert import_local_data.main(["--email", "ada@example.com", "--from", str(source)]) == 0

    with acting_as(ADA):
        jobs = jobs_repo.search_jobs(include_unmatched=True)
        assert len(jobs) == 1
        job = jobs[0]
        assert job.fit_score == 0.8 and job.application is not None
        assert job.application.status == "applied"
        sessions = interviews.list_sessions()
        assert [(row.id, row.job_id) for row in sessions] == [("sess000000000001", job.id)]
        assert [answer.is_probe for answer in sessions[0].answers] == [True]
        assert [fact.text for fact in memory.list_facts()] == ["Stays in Stuttgart"]
    with acting_as(GRACE):
        assert jobs_repo.count_jobs() == 0
        assert memory.count() == 0


# ------------------------------------------------------- the whole server


def test_the_server_on_postgres_keeps_signed_in_users_apart(supabase_like, monkeypatch):
    """Sign-in token to row-level security, through real HTTP routes."""
    from fastapi.testclient import TestClient

    from career_copilot.api import auth
    from career_copilot.api.app import create_app
    from tests.api import test_auth as tokens

    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("CC_WARM_MODELS", "false")
    monkeypatch.setenv("SUPABASE_URL", tokens.PROJECT)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test_0123456789abcdef")
    monkeypatch.setattr(
        auth,
        "_fetch_keys",
        lambda _url: {tokens.KID: jwt.PyJWK(tokens._jwk(tokens._PRIVATE_KEY, tokens.KID))},
    )
    get_settings.cache_clear()
    auth.clear_key_cache()

    ada = {"Authorization": f"Bearer {tokens._token(sub=ADA)}"}
    grace = {"Authorization": f"Bearer {tokens._token(sub=GRACE)}"}
    with TestClient(create_app()) as client:
        made = client.post("/api/memory", json={"text": "Only remote roles"}, headers=ada)
        assert made.status_code == 201
        assert client.get("/api/memory", headers=grace).json() == []
        assert client.delete(f"/api/memory/{made.json()['id']}", headers=grace).status_code == 404
        assert len(client.get("/api/memory", headers=ada).json()) == 1
    auth.clear_key_cache()


def test_cvs_and_their_vectors_are_per_account_on_postgres(supabase_like, fake_embedder):
    from career_copilot.core.types import Profile
    from career_copilot.rag import personal
    from career_copilot.storage import resumes

    cv = "# Ada\n\n## Summary\n\n" + "Analytical engine programmer and Bernoulli numbers. " * 6
    with acting_as(ADA):
        resume = resumes.save(profile=Profile.DEVOPS, text=cv, filename="cv.pdf", label="Ada")
        assert personal.index_resume(resume) > 0
        assert personal.load_corpus().dense("Bernoulli numbers", k=3)
    with acting_as(GRACE):
        assert not personal.load_corpus()
        assert resumes.get(resume.id) is None


def test_the_daily_allowance_counts_per_account_on_postgres(supabase_like, monkeypatch):
    from career_copilot.storage import allowance

    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    with acting_as(ADA):
        allowance.count(0.001)
        allowance.count(0.001)
        assert allowance.today().used == 2
    with acting_as(GRACE):
        assert allowance.today().used == 0


def test_the_monthly_ceiling_sees_every_accounts_spending(supabase_like, monkeypatch):
    """One instance's log file is not the month; the database is."""
    from career_copilot.core.usage import month_to_date_usd
    from career_copilot.storage import allowance

    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    with acting_as(ADA):
        allowance.count(0.25)
    with acting_as(GRACE):
        allowance.count(0.5)
    assert allowance.month_total_usd() == pytest.approx(0.75)
    assert month_to_date_usd() >= 0.75


def test_the_daily_agent_finds_the_accounts_due_on_postgres(supabase_like, monkeypatch):
    """The scheduler lists accounts across the owner filter - ids only.

    Connected as the stand-in for Supabase's `postgres` role (no superuser,
    allowed past row-level security), exactly as on Supabase: an account with a
    CV and no run today is due; one that ran, or has no CV, is not.
    """
    from career_copilot.agent import daily
    from career_copilot.core.types import Profile
    from career_copilot.storage import resumes as resumes_repo
    from career_copilot.storage.models import AgentRun

    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    with acting_as(ADA):
        resumes_repo.save(profile=Profile.DEVOPS, text="Kubernetes.", filename="a.md", label="A")
    with acting_as(GRACE):
        resumes_repo.save(profile=Profile.DEVOPS, text="Terraform.", filename="g.md", label="G")
        with db_module.session_scope() as session:
            session.add(
                AgentRun(id="run-grace-1", day=daily.today(), trigger="manual", status="done")
            )

    assert daily.owners_due() == [ADA]
    # And inside an account the agent sees only that account's run.
    with acting_as(ADA):
        assert daily.run_today() is None
    with acting_as(GRACE):
        found = daily.run_today()
        assert found is not None
        assert found.id == "run-grace-1"


def test_a_run_that_stopped_at_the_check_is_due_again_and_restarts_in_its_own_row_on_postgres(
    supabase_like, monkeypatch
):
    """The row lock and the restart work under row-level security, and an
    account can restart only its own run."""
    from career_copilot.agent import daily
    from career_copilot.core.types import Profile
    from career_copilot.storage import resumes as resumes_repo
    from career_copilot.storage.models import AgentRun

    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()
    with acting_as(GRACE):
        resumes_repo.save(profile=Profile.DEVOPS, text="Terraform.", filename="g.md", label="G")
        with db_module.session_scope() as session:
            session.add(
                AgentRun(id="run-grace-2", day=daily.today(), trigger="manual", status="skipped")
            )

    assert GRACE in daily.owners_due()
    with acting_as(ADA):
        assert daily._reclaim_skipped("manual") is None
    with acting_as(GRACE):
        again = daily._reclaim_skipped("schedule")
        assert again is not None
        assert (again.id, again.status, again.trigger) == ("run-grace-2", "running", "schedule")
        assert daily._reclaim_skipped("manual") is None  # running now, not skipped


# ------------------------------------------------- the operator's limits


def test_the_app_role_can_read_the_operator_limits_but_never_change_them(supabase_like):
    """A bug in any per-account route must not be able to raise the limits."""
    from career_copilot.storage import limits

    limits.save(daily_model_calls=42, economy_at_percent=None, economy_model=None)
    with acting_as(ADA), db_module.session_scope() as session:
        assert (
            session.execute(
                text("SELECT daily_model_calls FROM praxa.operator_limits")
            ).scalar_one()
            == 42
        )
    with (
        pytest.raises(db_module.StorageError),
        acting_as(ADA),
        db_module.session_scope() as session,
    ):
        session.execute(text("UPDATE praxa.operator_limits SET daily_model_calls = 5000"))
    assert limits.current().daily_model_calls == 42


# ------------------------------------------------------ erasing an account


def test_erasing_an_account_on_postgres_removes_its_rows_and_its_sign_in(supabase_like):
    from career_copilot.storage import account

    _seed()
    with acting_as(ADA):
        erasure = account.erase_current_account()
    assert erasure.sign_in_removed is True
    with acting_as(ADA):
        assert memory.count() == 0
        assert jobs_repo.count_jobs() == 0
    with acting_as(GRACE):
        assert memory.count() == 1
    with psycopg.connect(_URL) as connection:
        emails = [row[0] for row in connection.execute("SELECT email FROM auth.users")]
    assert emails == ["grace@example.com"]
