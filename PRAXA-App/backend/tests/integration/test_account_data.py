"""Erasing an account and exporting it: everything of one account, nothing of another.

Two owners, "ada" and "grace", each keep data in most tables. Erasing Ada must
leave no row of hers in *any* table, and every row of Grace's untouched. The
export must hold Ada's rows and only hers.

"Any table" is enforced, not listed: `owned_models` walks every `Owned` model,
and the first test fails if a table whose rows belong to an account were ever
missing from it - so a table added later is erased and exported without
anyone remembering to add it.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import func, select

from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.storage import account, allowance, feedback, interviews, memory, postgres
from career_copilot.storage import db as db_module
from career_copilot.storage import documents as documents_repo
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import resumes as resumes_repo
from career_copilot.storage import roles as roles_repo
from career_copilot.storage.db import get_engine
from career_copilot.storage.owner import acting_as

ADA = "11111111-aaaa-4aaa-8aaa-111111111111"
GRACE = "22222222-bbbb-4bbb-8bbb-222222222222"


@pytest.fixture()
def database(isolated_settings):
    db_module.init_db()


def _seed(owner: str) -> None:
    """One person's ordinary use: a posting they applied to, an interview, a
    remembered fact, a rating, a CV, a target role, a kept document, usage."""
    with acting_as(owner):
        job = jobs_repo.upsert_job(
            source="test",
            title="DevOps Engineer",
            company="Bosch",
            location="Stuttgart",
            description="Kubernetes, Terraform, GitLab CI.",
            profile=Profile.DEVOPS,
        )
        jobs_repo.set_application_status(job.id, ApplicationStatus.APPLIED)
        interviews.start_session(
            profile=Profile.DEVOPS, persona="friendly", difficulty="standard", job_id=job.id
        )
        memory.remember("prefers remote work", category="preference", origin="stated")
        feedback.rate(
            message_id=f"m-{owner[:4]}",
            thread_id="t-1",
            rating="down",
            mode="chat",
            model="openai/gpt-4o-mini",
            question="what is TARA?",
            answer="An answer.",
        )
        resumes_repo.save(
            profile=Profile.DEVOPS,
            text="# Ada Example\nDevOps engineer.",
            filename="cv.md",
            label="CV",
        )
        roles_repo.add("Platform Engineer", Profile.DEVOPS)
        documents_repo.save(
            kind="cv",
            profile="devops",
            language="en",
            job_id=job.id,
            job_label="DevOps Engineer at Bosch",
            stem="cv-bosch",
            body="# CV",
        )
        allowance._increment("2026-10-06", 0.001)


def _counts(owner: str) -> dict[str, int]:
    """Rows per owned table for `owner`, read outside every filter."""
    counts: dict[str, int] = {}
    with get_engine().connect() as connection:
        for owned in account.owned_models():
            counts[owned.name] = int(
                connection.execute(
                    select(func.count())
                    .select_from(owned.table)
                    .where(owned.table.c.owner_id == owner)
                ).scalar_one()
            )
    return counts


def test_every_table_an_account_owns_is_erased_and_exported():
    assert sorted(owned.name for owned in account.owned_models()) == postgres.owned_tables()


def test_children_come_before_their_parents():
    order = [owned.name for owned in account.owned_models()]
    assert order.index("interview_answers") < order.index("interview_sessions")
    assert order.index("applications") < order.index("jobs")
    assert order.index("resume_chunks") < order.index("resumes")


def test_erasing_removes_every_row_of_the_account_and_none_of_anyone_else(database):
    _seed(ADA)
    _seed(GRACE)
    graces_before = _counts(GRACE)
    assert sum(_counts(ADA).values()) >= 8

    with acting_as(ADA):
        erasure = account.erase_current_account()

    assert sum(_counts(ADA).values()) == 0
    assert _counts(GRACE) == graces_before
    assert sum(erasure.rows.values()) >= 8
    # SQLite: there is no Supabase user table, so no sign-in to remove.
    assert erasure.sign_in_removed is False


def test_the_export_holds_the_accounts_rows_and_only_those(database):
    _seed(ADA)
    _seed(GRACE)

    with acting_as(ADA):
        exported = account.export_current_account()

    assert set(exported) == set(postgres.owned_tables())
    assert len(exported["jobs"]) == 1
    assert exported["memory_facts"][0]["text"] == "prefers remote work"
    assert exported["resumes"][0]["text"].startswith("# Ada Example")
    for rows in exported.values():
        for row in rows:
            assert "owner_id" not in row
    # Plain data: it must survive being written as JSON.
    json.dumps(exported)
    assert GRACE not in json.dumps(exported)


def test_search_vectors_are_left_out_of_the_export(database):
    with acting_as(ADA):
        exported = account.export_current_account()
    assert "embedding" not in {key for row in exported["resume_chunks"] for key in row}


def test_deleting_one_job_keeps_the_work_made_for_it(database):
    _seed(ADA)
    with acting_as(ADA):
        job_id = jobs_repo.search_jobs()[0].id
        assert jobs_repo.delete_job(job_id)
        assert jobs_repo.get_job(job_id) is None
        assert not jobs_repo.delete_job(job_id)
        # The interview and the document made for it are the person's own work.
        assert interviews.totals()["sessions"] == 1
        assert len(documents_repo.list_documents()) == 1


def test_one_account_cannot_delete_anothers_job(database):
    _seed(ADA)
    with acting_as(ADA):
        job_id = jobs_repo.search_jobs()[0].id
    with acting_as(GRACE):
        assert not jobs_repo.delete_job(job_id)
    with acting_as(ADA):
        assert jobs_repo.get_job(job_id) is not None


def test_deleting_interview_history_is_per_account(database):
    _seed(ADA)
    _seed(GRACE)
    with acting_as(ADA):
        assert interviews.delete_all_sessions() == 1
        assert interviews.totals()["sessions"] == 0
    with acting_as(GRACE):
        assert interviews.totals()["sessions"] == 1


# ------------------------------------------------------ the operator's view


def test_the_operator_sees_every_accounts_spending_by_pseudonym(database):
    from career_copilot.storage import operator_stats

    _seed(ADA)
    _seed(GRACE)
    with acting_as(ADA):
        allowance._increment("2026-10-06", 0.002)

    spent = operator_stats.spending(today=date(2026, 10, 6))
    assert spent.active_today == 2
    assert spent.calls_today == 3
    assert round(spent.cost_today_usd, 6) == 0.004
    names = {use.who for use in spent.accounts}
    assert names == {operator_stats.pseudonym(ADA), operator_stats.pseudonym(GRACE)}
    assert all(name.startswith("user-") and ADA not in name for name in names)
    # The heavier account first.
    assert spent.accounts[0].who == operator_stats.pseudonym(ADA)


def test_the_operator_sees_ratings_across_accounts_with_the_rated_answer(database):
    from career_copilot.storage import operator_stats

    _seed(ADA)
    _seed(GRACE)
    report = operator_stats.feedback_report()
    assert (report.votes, report.unhelpful, report.accounts) == (2, 2, 2)
    assert report.unhelpful_share == 1.0
    assert report.by_mode == [("chat", 2, 2)]
    assert report.recent_unhelpful[0].question == "what is TARA?"
