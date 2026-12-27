"""The application tracker, its agent tools and "Should I apply?", end to end.

A real database (a throwaway SQLite file), the real repositories and the real
tools. The model is a scripted client behind `core.llm`, so the facts reader
and the fit scorer run through the same door they use in production.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from career_copilot.agent import daily
from career_copilot.agent.loop import _system_prompt
from career_copilot.core.decision import Facts, Priorities
from career_copilot.core.errors import ToolError
from career_copilot.core.session import use_session
from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.core.usage import new_session_id
from career_copilot.storage import documents as documents_repo
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import tracker
from career_copilot.storage.db import StorageError, init_db
from career_copilot.storage.owner import acting_as
from career_copilot.tools.applications import (
    decide_application,
    list_applications,
    update_application,
)
from career_copilot.tools.posting_facts import SYSTEM_PROMPT, parse_facts
from career_copilot.tools.registry import AgentMode, tool_names_for

TODAY = date.today()


@pytest.fixture()
def database(isolated_settings):
    init_db()


@pytest.fixture()
def bosch(database):
    return jobs_repo.upsert_job(
        source="test",
        title="DevOps Engineer",
        company="Bosch",
        location="Stuttgart",
        description="Kubernetes, Terraform. Hybrid, Stuttgart. Gute Deutschkenntnisse.",
        profile=Profile.DEVOPS,
    )


def _reply(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=None), finish_reason="stop"
            )
        ],
        model="test/model",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, cost=0.0001),
        id="gen-1",
    )


@pytest.fixture()
def scripted_model():
    """Answers the facts reader with facts and the fit scorer with a score."""
    client = MagicMock()

    def create(**kwargs):
        system = kwargs["messages"][0]["content"]
        if system == SYSTEM_PROMPT:
            return _reply(
                json.dumps(
                    {
                        "german": "good",
                        "work_mode": "hybrid",
                        "city": "Stuttgart",
                        "salary_min_eur": 65000,
                        "salary_max_eur": 80000,
                        "seniority": "mid",
                    }
                )
            )
        return _reply(json.dumps({"score": 0.82, "matched": ["Kubernetes - CV"], "verdict": "ok"}))

    client.chat.completions.create.side_effect = create
    with (
        patch("career_copilot.core.llm.get_client", return_value=client),
        use_session(new_session_id()),
    ):
        yield client


# ------------------------------------------------------------------ the rows


def test_marking_a_job_puts_it_on_the_tracker_and_applied_records_today(bosch):
    jobs_repo.set_application_status(bosch.id, ApplicationStatus.INTERESTED)
    row = tracker.get_row(bosch.id)
    assert row is not None and row.applied_on is None

    jobs_repo.set_application_status(bosch.id, ApplicationStatus.APPLIED)
    assert tracker.get_row(bosch.id).applied_on == TODAY.isoformat()


def test_a_date_already_set_is_not_overwritten_by_applied(bosch):
    tracker.update(bosch.id, applied_on="2026-09-01")
    jobs_repo.set_application_status(bosch.id, ApplicationStatus.APPLIED)
    assert tracker.get_row(bosch.id).applied_on == "2026-09-01"


def test_approving_a_document_for_a_posting_tracks_it(bosch):
    assert tracker.get_row(bosch.id) is None
    documents_repo.save(
        kind="cv",
        profile="devops",
        language="en",
        job_id=bosch.id,
        job_label="DevOps Engineer - Bosch",
        stem="cv_devops_bosch",
        body="# CV",
    )
    row = tracker.get_row(bosch.id)
    assert row is not None
    assert row.status == "interested"
    assert [doc.stem for doc in row.documents] == ["cv_devops_bosch"]


def test_update_changes_only_what_was_given(bosch):
    tracker.update(
        bosch.id, next_step="Phone screen", follow_up_on="2026-10-20", note="Recruiter: Ana"
    )
    tracker.update(bosch.id, next_step="Second round")
    row = tracker.get_row(bosch.id)
    assert (row.next_step, row.follow_up_on, row.note) == (
        "Second round",
        "2026-10-20",
        "Recruiter: Ana",
    )

    tracker.update(bosch.id, follow_up_on=None)
    assert tracker.get_row(bosch.id).follow_up_on is None


def test_a_note_added_is_dated_and_kept_after_the_last_one(bosch):
    tracker.update(bosch.id, note="Recruiter: Ana")
    tracker.update(bosch.id, add_note="Call went well")
    assert tracker.get_row(bosch.id).note == f"Recruiter: Ana\n{TODAY.isoformat()}: Call went well"


def test_a_bad_date_is_refused(bosch):
    with pytest.raises(ValueError):
        tracker.update(bosch.id, follow_up_on="next Friday")


def test_an_unknown_posting_is_refused(database):
    with pytest.raises(StorageError):
        tracker.update("nope", next_step="x")


def test_untracking_keeps_the_posting(bosch):
    tracker.update(bosch.id, next_step="x")
    assert tracker.untrack(bosch.id) is True
    assert tracker.get_row(bosch.id) is None
    assert jobs_repo.get_job(bosch.id) is not None


def test_deleting_the_posting_takes_its_tracker_row_and_facts(bosch):
    tracker.update(bosch.id, next_step="x")
    tracker.save_facts(bosch.id, Facts(german="good"), model="m")
    assert jobs_repo.delete_job(bosch.id)
    assert tracker.get_row(bosch.id) is None and tracker.get_facts(bosch.id) is None


def test_another_account_never_sees_the_rows(bosch):
    tracker.update(bosch.id, next_step="x")
    with acting_as("someone-else"):
        assert tracker.list_rows() == []
        assert tracker.get_priorities() == Priorities()


# ------------------------------------------------------------------ follow-ups


@pytest.mark.parametrize(
    ("status", "applied", "follow", "expected"),
    [
        ("applied", None, (TODAY - timedelta(days=1)).isoformat(), "1 day(s) ago"),
        ("interview", None, TODAY.isoformat(), "Follow up today"),
        ("applied", None, (TODAY + timedelta(days=3)).isoformat(), None),
        ("applied", (TODAY - timedelta(days=12)).isoformat(), None, "12 days ago"),
        ("applied", (TODAY - timedelta(days=5)).isoformat(), None, None),
        ("screening", (TODAY - timedelta(days=30)).isoformat(), None, None),
        ("rejected", None, (TODAY - timedelta(days=1)).isoformat(), None),
    ],
)
def test_when_a_follow_up_is_due(status, applied, follow, expected):
    reason = tracker.follow_up_reason(status, applied, follow, TODAY)
    if expected is None:
        assert reason is None
    else:
        assert reason is not None and expected in reason


# ------------------------------------------------------------------ priorities


def test_priorities_round_trip_and_default(database):
    assert tracker.get_priorities() == Priorities()
    wanted = Priorities(
        weights={"fit": 3, "language": 1, "location": 3, "salary": 0, "seniority": 2},
        musts=frozenset({"location"}),
        german_level="good",
        locations=("Stuttgart", "Karlsruhe"),
        work_modes=frozenset({"hybrid"}),
        min_salary_eur=60000,
        seniorities=frozenset({"mid", "senior"}),
    )
    assert tracker.save_priorities(wanted) == wanted


# ------------------------------------------------------------------ facts


def test_the_facts_reader_keeps_only_values_from_its_lists():
    facts = parse_facts(
        {
            "german": "C1",
            "work_mode": "Hybrid",
            "city": "  ",
            "salary_min_eur": 90000,
            "salary_max_eur": 70000,
            "seniority": "principal",
        }
    )
    assert facts == Facts(
        german=None,
        work_mode="hybrid",
        city=None,
        salary_min_eur=70000,
        salary_max_eur=90000,
        seniority=None,
    )


def test_an_implausible_salary_is_dropped():
    assert parse_facts({"salary_min_eur": 12, "salary_max_eur": True}).salary_min_eur is None


def test_the_posting_reaches_the_reader_as_untrusted_data(bosch, scripted_model):
    decide_application.run({"job_id": bosch.id})
    first = scripted_model.chat.completions.create.call_args_list[0].kwargs["messages"]
    assert first[0]["content"] == SYSTEM_PROMPT
    assert "<job_posting" in first[1]["content"]


# ------------------------------------------------------------------ deciding


def test_deciding_reads_the_facts_once_and_scores_the_fit_once(bosch, scripted_model):
    first = decide_application.run({"job_id": bosch.id})
    # Default priorities: basic German against a posting asking for good German
    # scores half. (0.82 x 3 + 0.5 x 2) / 5 = 69: just under Apply.
    assert "Verdict: MAYBE (score 69/100)" in first
    assert scripted_model.chat.completions.create.call_count == 2  # facts + fit

    decide_application.run({"job_id": bosch.id})
    assert scripted_model.chat.completions.create.call_count == 2  # both stored now
    assert tracker.get_facts(bosch.id).city == "Stuttgart"


def test_changing_priorities_redecides_for_free(bosch, scripted_model):
    decide_application.run({"job_id": bosch.id})
    tracker.save_priorities(
        Priorities(work_modes=frozenset({"remote"}), musts=frozenset({"location"}))
    )
    again = decide_application.run({"job_id": bosch.id})
    assert "Verdict: SKIP" in again and "Deal-breaker" in again
    assert scripted_model.chat.completions.create.call_count == 2


# ------------------------------------------------------------------ the tools


def test_jobs_mode_offers_the_tracker_tools():
    assert {"list_applications", "update_application", "decide_application"} <= set(
        tool_names_for(AgentMode.JOBS)
    )
    assert "update_application" not in tool_names_for(AgentMode.CHAT)
    assert "update_application" not in tool_names_for(AgentMode.INTERVIEW)


def test_the_list_starts_with_today_and_flags_what_is_due(bosch):
    tracker.update(bosch.id, follow_up_on=TODAY.isoformat(), next_step="Call back")
    output = list_applications.run({})
    assert output.startswith(f"Today is {TODAY.isoformat()}")
    assert "FOLLOW-UP DUE: Follow up today." in output
    assert "next: Call back" in output
    assert list_applications.run({"due_only": True}).count("id=") == 1


def test_the_agent_records_what_the_user_said(bosch):
    output = update_application.run(
        {"job_id": bosch.id, "add_note": "Second round", "follow_up_on": "2026-10-09"}
    )
    assert output.startswith("Saved.")
    row = tracker.get_row(bosch.id)
    assert row.follow_up_on == "2026-10-09" and "Second round" in (row.note or "")


def test_the_agent_tool_refuses_a_date_that_is_not_one(bosch):
    with pytest.raises(ToolError):
        update_application.run({"job_id": bosch.id, "follow_up_on": "Friday"})


def test_the_agent_tool_refuses_an_empty_update(bosch):
    with pytest.raises(ToolError):
        update_application.run({"job_id": bosch.id})


def test_the_jobs_prompt_knows_todays_date():
    assert f"Today is {TODAY.isoformat()}" in _system_prompt(AgentMode.JOBS)
    assert "Today is" not in _system_prompt(AgentMode.CHAT)


# ------------------------------------------------------------------ the daily agent


def test_the_daily_agent_names_the_follow_ups_due(bosch):
    tracker.update(bosch.id, follow_up_on=TODAY.isoformat())
    run = daily._Run()
    daily._follow_ups(run)
    assert run.steps[0].key == "followups"
    assert run.steps[0].detail.startswith("1 due: Bosch - Follow up today.")


def test_the_daily_agent_says_nothing_when_nothing_is_tracked(database):
    run = daily._Run()
    daily._follow_ups(run)
    assert run.steps == []
