"""Every account sees its own rows and nobody else's (defect W25).

These run on SQLite, where the only thing keeping two accounts apart is the
owner filter in `storage.db` - so they test that filter on its own. The same
rules are tested against Postgres, with row-level security as a second line,
in `tests/postgres/test_row_level_security.py`.

Two owners, "ada" and "grace", do the same things; each test checks that
neither can read, change or delete what the other did.
"""

from __future__ import annotations

import sqlite3

import pytest

from career_copilot.api import threads
from career_copilot.core.config import get_settings
from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.documents.drafts import Draft, DraftStore
from career_copilot.storage import db as db_module
from career_copilot.storage import feedback, interviews, memory
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage.db import StorageError, session_scope
from career_copilot.storage.models import Job, MemoryFact, job_fingerprint
from career_copilot.storage.owner import (
    LOCAL_OWNER,
    OwnerMissingError,
    acting_as,
    current_owner,
    owned_id,
)

ADA = "11111111-aaaa-4aaa-8aaa-111111111111"
GRACE = "22222222-bbbb-4bbb-8bbb-222222222222"


@pytest.fixture()
def database(isolated_settings):
    db_module.init_db()
    threads.clear()
    yield
    threads.clear()


def _posting(title: str = "DevOps Engineer") -> Job:
    return jobs_repo.upsert_job(
        source="test",
        title=title,
        company="Bosch",
        location="Stuttgart",
        description="Kubernetes, Terraform, GitLab CI.",
        profile=Profile.DEVOPS,
    )


# ----------------------------------------------------------------- the owner


def test_with_sign_in_off_there_is_one_local_owner(isolated_settings):
    assert current_owner() == LOCAL_OWNER


def test_with_sign_in_on_no_owner_means_no_data(isolated_settings, monkeypatch):
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    get_settings.cache_clear()

    with pytest.raises(OwnerMissingError):
        current_owner()
    with pytest.raises(OwnerMissingError):
        jobs_repo.count_jobs()


def test_acting_as_ends_with_the_block(isolated_settings):
    with acting_as(ADA):
        assert current_owner() == ADA
        with acting_as(GRACE):
            assert current_owner() == GRACE
        assert current_owner() == ADA
    assert current_owner() == LOCAL_OWNER


def test_an_empty_owner_is_refused(isolated_settings):
    with pytest.raises(OwnerMissingError), acting_as("  "):
        pass


def test_the_local_owner_keeps_the_old_job_ids(isolated_settings):
    natural = job_fingerprint("Bosch", "DevOps Engineer", "Stuttgart")
    assert owned_id(natural) == natural
    with acting_as(ADA):
        ada = owned_id(natural)
    with acting_as(GRACE):
        grace = owned_id(natural)
    assert len({natural, ada, grace}) == 3
    assert len(ada) == len(natural)


# ------------------------------------------------------------------- jobs


def test_two_accounts_saving_the_same_posting_get_a_row_each(database):
    with acting_as(ADA):
        ada_job = _posting()
        jobs_repo.set_fit_score(ada_job.id, 0.9)
    with acting_as(GRACE):
        grace_job = _posting()

    assert ada_job.id != grace_job.id
    with acting_as(GRACE):
        assert jobs_repo.count_jobs() == 1
        mine = jobs_repo.get_job(grace_job.id)
        assert mine is not None and mine.fit_score is None
    with acting_as(ADA):
        assert jobs_repo.count_jobs() == 1
        mine = jobs_repo.get_job(ada_job.id)
        assert mine is not None and mine.fit_score == 0.9


def test_another_accounts_job_is_not_found(database):
    with acting_as(ADA):
        job = _posting()
    with acting_as(GRACE):
        assert jobs_repo.get_job(job.id) is None
        assert jobs_repo.search_jobs() == []
        jobs_repo.set_fit_score(job.id, 0.1)  # silently nothing
        with pytest.raises(StorageError):
            jobs_repo.set_application_status(job.id, ApplicationStatus.APPLIED)
    with acting_as(ADA):
        stored = jobs_repo.get_job(job.id)
        assert stored is not None and stored.fit_score is None and stored.application is None


def test_the_funnel_counts_only_your_applications(database):
    with acting_as(ADA):
        jobs_repo.set_application_status(_posting().id, ApplicationStatus.APPLIED)
        jobs_repo.set_application_status(_posting(title="SRE").id, ApplicationStatus.APPLIED)
    with acting_as(GRACE):
        jobs_repo.set_application_status(_posting().id, ApplicationStatus.INTERVIEW)

        funnel = jobs_repo.funnel_counts()
        assert funnel[str(ApplicationStatus.APPLIED)] == 0
        assert funnel[str(ApplicationStatus.INTERVIEW)] == 1
        assert len(jobs_repo.list_applications()) == 1


# ----------------------------------------------------------------- memory


def test_both_accounts_can_hold_the_same_fact(database):
    with acting_as(ADA):
        memory.remember("Wants to stay in Stuttgart", category="location")
    with acting_as(GRACE):
        memory.remember("Wants to stay in Stuttgart", category="location")
        assert memory.count() == 1

    with acting_as(ADA):
        assert [fact.text for fact in memory.list_facts()] == ["Wants to stay in Stuttgart"]


def test_forgetting_reaches_only_your_own_facts(database):
    with acting_as(ADA):
        ada_fact = memory.remember("Remote only", category="work_mode")
    assert ada_fact is not None
    with acting_as(GRACE):
        memory.remember("Open to relocation", category="location")
        assert memory.forget(ada_fact.id) is False
        assert memory.clear() == 1
    with acting_as(ADA):
        assert [fact.text for fact in memory.list_facts()] == ["Remote only"]


def test_the_memory_cap_is_per_account(database):
    with acting_as(ADA):
        for n in range(memory.MAX_PER_CATEGORY):
            memory.remember(f"Ada preference number {n}", category="other")
    with acting_as(GRACE):
        for n in range(memory.MAX_PER_CATEGORY + 2):
            memory.remember(f"Grace preference number {n}", category="other")
        assert memory.count() == memory.MAX_PER_CATEGORY
    with acting_as(ADA):
        assert memory.count() == memory.MAX_PER_CATEGORY


# ------------------------------------------------------- feedback, interviews


def test_ratings_are_per_account(database):
    rating = {
        "message_id": "m-1",
        "thread_id": "t-1",
        "mode": "chat",
        "model": "test/model",
        "question": "q",
        "answer": "a",
    }
    with acting_as(ADA):
        feedback.rate(rating="up", **rating)
    with acting_as(GRACE):
        feedback.rate(rating="down", **rating)
        assert feedback.tally().down == 1 and feedback.tally().up == 0
        assert feedback.unrate("m-1") is True
    with acting_as(ADA):
        assert feedback.tally().up == 1


def test_interview_history_is_per_account(database):
    with acting_as(ADA):
        session = interviews.start_session(
            profile=Profile.DEVOPS, persona="friendly", difficulty="standard"
        )
    with acting_as(GRACE):
        assert interviews.get_session(session.id) is None
        assert interviews.list_sessions() == []
        assert interviews.totals()["sessions"] == 0
    with acting_as(ADA):
        assert [row.id for row in interviews.list_sessions()] == [session.id]


# ------------------------------------------------------------ the guardrails


def test_a_row_stamped_for_someone_else_is_refused(database):
    with acting_as(ADA), pytest.raises(StorageError), session_scope() as session:
        session.add(
            MemoryFact(owner_id=GRACE, fingerprint="f" * 16, category="other", text="planted fact")
        )
    with acting_as(GRACE):
        assert memory.count() == 0


def test_a_row_cannot_change_hands(database):
    with acting_as(ADA):
        fact = memory.remember("Remote only", category="work_mode")
        assert fact is not None
        with pytest.raises(StorageError), session_scope() as session:
            row = session.get(MemoryFact, fact.id)
            assert row is not None
            row.owner_id = GRACE
    with acting_as(GRACE):
        assert memory.count() == 0


# ------------------------------------------------- state that is not in the DB


def test_a_chat_thread_id_opens_only_your_own_conversation(isolated_settings):
    threads.clear()
    with acting_as(ADA):
        threads.get("shared-id").record("my question", "my answer")
    with acting_as(GRACE):
        assert threads.get("shared-id").history() == []
    with acting_as(ADA):
        assert len(threads.get("shared-id").history()) == 2
    threads.clear()


def test_a_draft_is_visible_only_to_whoever_generated_it(isolated_settings):
    store = DraftStore(limit=2)

    def put() -> Draft:
        return store.put(
            kind="cv",
            profile=Profile.DEVOPS,
            language="en",
            job_label="DevOps - Bosch",
            job_id=None,
            job_slug="bosch",
            body="the tailored CV",
        )

    with acting_as(ADA):
        draft = put()
    with acting_as(GRACE):
        assert store.get(draft.draft_id) is None
        assert store.pop(draft.draft_id) is None
        assert store.list() == []
        for _ in range(3):
            put()
        assert len(store.list()) == 2
    with acting_as(ADA):
        assert [item.draft_id for item in store.list()] == [draft.draft_id]


# ------------------------------------------------ a database from before accounts


def test_an_old_database_file_gets_owner_columns_and_keeps_its_rows(isolated_settings):
    path = isolated_settings.db_path
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE memory_facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint VARCHAR(16) UNIQUE,
            category VARCHAR(20),
            text VARCHAR(300),
            origin VARCHAR(10),
            created_at DATETIME,
            last_seen_at DATETIME
        );
        INSERT INTO memory_facts (fingerprint, category, text, origin, created_at, last_seen_at)
        VALUES ('abcdef0123456789', 'location', 'Stays in Stuttgart', 'stated',
                '2026-09-01 10:00:00', '2026-09-01 10:00:00');
        """
    )
    connection.commit()
    connection.close()

    db_module.reset_engine()
    db_module.init_db()

    assert [fact.text for fact in memory.list_facts()] == ["Stays in Stuttgart"]
    with acting_as(ADA):
        assert memory.list_facts() == []


def test_saved_documents_are_per_account(database):
    from career_copilot.storage import documents as documents_repo

    with acting_as(ADA):
        kept = documents_repo.save(
            kind="cv",
            profile="devops",
            language="en",
            job_id=None,
            job_label="DevOps at Bosch",
            stem="cv_devops_bosch",
            body="# Ada",
        )
    with acting_as(GRACE):
        assert documents_repo.get(kept.id) is None
        assert documents_repo.list_documents() == []
        assert documents_repo.delete(kept.id) is False
    with acting_as(ADA):
        assert [document.id for document in documents_repo.list_documents()] == [kept.id]
