"""Study packs: what to read for a posting, and a quiz built only from it.

A real Chroma store over the sample library, the real hybrid search, a real
database. The model is scripted behind `core.llm`: it names topics, then
writes a quiz - and some of what it writes is deliberately broken, to prove
the checks drop it.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from career_copilot.agent import daily
from career_copilot.api.app import create_app
from career_copilot.core.config import get_settings
from career_copilot.core.errors import ToolError
from career_copilot.core.session import use_session
from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.core.usage import new_session_id
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import study as study_repo
from career_copilot.storage.db import init_db
from career_copilot.storage.owner import acting_as
from career_copilot.tools import study
from career_copilot.tools.study import QUIZ_PROMPT, TOPICS_PROMPT, parse_quiz, parse_topics

GOOD = {
    "question": "What happens to a container that exceeds its memory limit?",
    "options": ["It is OOMKilled", "It is rescheduled", "Nothing", "It gets more memory"],
    "answer": 0,
    "explanation": "The kernel terminates it and reports OOMKilled.",
    "source": 1,
}


def _reply(payload: object) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=json.dumps(payload), tool_calls=None),
                finish_reason="stop",
            )
        ],
        model="test/model",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10, cost=0.0001),
        id="gen-1",
    )


def _model(topics: list[str], quiz: list[object]) -> MagicMock:
    client = MagicMock()

    def create(**kwargs):
        system = kwargs["messages"][0]["content"]
        if system == TOPICS_PROMPT:
            return _reply({"topics": topics})
        assert system == QUIZ_PROMPT
        return _reply({"summaries": {"1": "Why limits matter."}, "quiz": quiz})

    client.chat.completions.create.side_effect = create
    return client


@pytest.fixture()
def job(indexed_kb):
    init_db()
    return jobs_repo.upsert_job(
        source="test",
        title="DevOps Engineer",
        company="Bosch",
        description="Kubernetes, memory limits, OOMKilled pods.",
        profile=Profile.DEVOPS,
    )


def _build(job, client: MagicMock) -> study_repo.Pack:
    with (
        patch("career_copilot.core.llm.get_client", return_value=client),
        use_session(new_session_id()),
    ):
        return study.build_pack(job)


# ------------------------------------------------------------------ parsing


def test_topics_are_trimmed_deduplicated_and_capped():
    topics = parse_topics({"topics": ["Kubernetes", "kubernetes", "  TARA  ", "a", "b", "c"]})
    assert topics == ["Kubernetes", "TARA", "a", "b"]
    assert parse_topics({"topics": "not a list"}) == []


@pytest.mark.parametrize(
    "broken",
    [
        {**GOOD, "options": ["a", "b", "c"]},  # three options
        {**GOOD, "options": ["a", "a", "b", "c"]},  # not all different
        {**GOOD, "answer": 4},  # no such option
        {**GOOD, "answer": True},  # a boolean is not an index
        {**GOOD, "source": 9},  # no such passage
        {**GOOD, "question": "  "},  # no question
        "not an object",
    ],
)
def test_a_question_that_fails_any_check_is_dropped(broken):
    _, questions = parse_quiz({"quiz": [broken]}, {1, 2})
    assert questions == []


def test_a_good_question_is_kept_and_at_most_five_are():
    summaries, questions = parse_quiz({"summaries": {"1": "x", "7": "y"}, "quiz": [GOOD] * 8}, {1})
    assert len(questions) == study.MAX_QUESTIONS
    assert summaries == {1: "x"}  # a summary for a passage that does not exist is dropped


# ------------------------------------------------------------------ building


def test_a_pack_is_built_from_the_library_and_never_from_a_cv(job):
    pack = _build(
        job, _model(["Kubernetes memory limits OOMKilled"], [GOOD, {**GOOD, "answer": 9}])
    )

    assert pack.topics == ["Kubernetes memory limits OOMKilled"]
    citations = [r.citation for r in pack.reading]
    assert any(c.startswith("kubernetes.md") for c in citations)
    # The sample CV mentions Kubernetes too; a study pack must not use it.
    assert not any(c.startswith("devops.md") for c in citations)
    assert len(pack.quiz) == 1  # the broken question was dropped
    assert pack.reading[0].summary == "Why limits matter."


def test_the_posting_reaches_the_topic_reader_as_untrusted_data(job):
    client = _model(["Kubernetes"], [GOOD])
    _build(job, client)
    first = client.chat.completions.create.call_args_list[0].kwargs["messages"]
    assert "<job_posting" in first[1]["content"]
    second = client.chat.completions.create.call_args_list[1].kwargs["messages"]
    assert "<retrieved_passages" in second[1]["content"]


def test_nothing_in_the_library_means_no_quiz_rather_than_an_invented_one(job, monkeypatch):
    monkeypatch.setattr(study, "_search", lambda topics: [])
    client = _model(["Wound care and patient hygiene"], [GOOD])
    pack = _build(job, client)
    assert pack.reading == [] and pack.quiz == []
    assert client.chat.completions.create.call_count == 1  # no quiz call was made


def test_no_topics_is_an_error_not_an_empty_pack(job):
    with pytest.raises(ToolError):
        _build(job, _model([], [GOOD]))


def test_building_again_replaces_the_pack_and_its_score(job):
    _build(job, _model(["Kubernetes"], [GOOD]))
    study.grade(job.id, [0])
    again = _build(job, _model(["Kubernetes"], [GOOD]))
    assert again.best_score is None and again.attempts == 0


# ------------------------------------------------------------------ grading


def test_grading_keeps_the_best_score(job):
    _build(job, _model(["Kubernetes"], [GOOD, {**GOOD, "answer": 1}]))
    first = study.grade(job.id, [0, 0])
    assert (first.score, first.total, first.best_score) == (1, 2, 1)
    assert first.results[1] == (False, 1, GOOD["explanation"])

    worse = study.grade(job.id, [None])
    assert (worse.score, worse.best_score, worse.attempts) == (0, 1, 2)


def test_grading_without_a_pack_is_refused(job):
    with pytest.raises(ToolError):
        study.grade(job.id, [0])


def test_deleting_the_posting_deletes_its_pack(job):
    _build(job, _model(["Kubernetes"], [GOOD]))
    jobs_repo.delete_job(job.id)
    assert study_repo.get(job.id) is None


def test_another_account_never_sees_the_pack(job):
    _build(job, _model(["Kubernetes"], [GOOD]))
    with acting_as("someone-else"):
        assert study_repo.get(job.id) is None


# ------------------------------------------------------------------ the agent


def test_the_daily_agent_prepares_packs_for_applied_jobs_only(job):
    other = jobs_repo.upsert_job(
        source="test", title="QA", company="Zeiss", description="x", profile=Profile.QA_TEST
    )
    jobs_repo.set_application_status(job.id, ApplicationStatus.APPLIED)
    jobs_repo.set_application_status(other.id, ApplicationStatus.INTERESTED)

    run = daily._Run()
    with patch("career_copilot.core.llm.get_client", return_value=_model(["Kubernetes"], [GOOD])):
        daily._study_packs(run)

    assert run.steps[0].key == "study"
    assert run.steps[0].detail == "Prepared for: Bosch."
    assert study_repo.job_ids_with_packs() == {job.id}

    # Done once: the next run has nothing left to prepare and says nothing.
    again = daily._Run()
    daily._study_packs(again)
    assert again.steps == []


# ------------------------------------------------------------------ the API


@pytest.fixture()
def client(job, monkeypatch):
    monkeypatch.setenv("CC_AUTH_REQUIRED", "false")
    monkeypatch.setenv("CC_WARM_MODELS", "false")
    get_settings.cache_clear()
    with TestClient(create_app()) as test_client:
        yield test_client


def test_the_page_never_sees_an_answer_before_sending_one(client, job):
    assert client.get(f"/api/applications/{job.id}/study").status_code == 404
    with patch("career_copilot.core.llm.get_client", return_value=_model(["Kubernetes"], [GOOD])):
        built = client.post(f"/api/applications/{job.id}/study").json()

    assert built["quiz"][0] == {
        "question": GOOD["question"],
        "options": GOOD["options"],
        "source": 1,
    }
    assert "answer" not in json.dumps(client.get(f"/api/applications/{job.id}/study").json())

    graded = client.post(f"/api/applications/{job.id}/study/answers", json={"answers": [0]}).json()
    assert graded["score"] == 1 and graded["results"][0]["answer"] == 0

    jobs_repo.set_application_status(job.id, ApplicationStatus.APPLIED)
    row = client.get("/api/applications").json()["rows"][0]
    assert row["study"] == {"questions": 1, "bestScore": 1, "attempts": 1}


def test_an_empty_pack_explains_itself(client, job, monkeypatch):
    monkeypatch.setattr(study, "_search", lambda topics: [])
    with patch("career_copilot.core.llm.get_client", return_value=_model(["Wound care"], [GOOD])):
        built = client.post(f"/api/applications/{job.id}/study").json()
    assert built["quiz"] == [] and "nothing on this posting" in built["note"]


def test_a_failed_model_call_is_a_502(client, job):
    # The suite's guard makes every model call fail, as an outage would.
    assert client.post(f"/api/applications/{job.id}/study").status_code == 502
