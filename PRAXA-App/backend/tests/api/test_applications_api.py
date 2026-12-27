"""The Applications page's routes: the table, edits, priorities and decide."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage.db import init_db
from career_copilot.tools.posting_facts import SYSTEM_PROMPT

TODAY = date.today().isoformat()


@pytest.fixture()
def job(client):
    init_db()
    return jobs_repo.upsert_job(
        source="test",
        title="QA Engineer",
        company="Zeiss",
        location="Oberkochen",
        description="Kubernetes, Terraform. Remote possible. English.",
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


def test_an_empty_tracker_says_today_and_the_default_priorities(client):
    body = client.get("/api/applications").json()
    assert body["today"] == TODAY
    assert body["rows"] == [] and body["due"] == 0
    assert body["priorities"]["weights"] == {
        "fit": 3,
        "language": 2,
        "location": 2,
        "salary": 1,
        "seniority": 1,
    }


def test_marking_a_job_on_the_jobs_page_shows_it_here(client, job):
    client.post(f"/api/jobs/{job.id}/status", json={"status": "applied"})
    rows = client.get("/api/applications").json()["rows"]
    assert len(rows) == 1
    assert rows[0]["company"] == "Zeiss"
    assert rows[0]["status"] == "applied"
    assert rows[0]["appliedOn"] == TODAY
    assert rows[0]["decision"] is None  # facts never read: nothing to decide from yet


def test_editing_a_cell_saves_just_that_cell(client, job):
    client.patch(f"/api/applications/{job.id}", json={"nextStep": "Tech interview"})
    row = client.patch(
        f"/api/applications/{job.id}", json={"followUpOn": TODAY, "note": "Ask about visa"}
    ).json()
    assert row["nextStep"] == "Tech interview"
    assert row["followUpOn"] == TODAY
    assert row["note"] == "Ask about visa"
    assert row["followUpDue"] == "Follow up today."
    assert client.get("/api/applications").json()["due"] == 1


def test_an_empty_string_clears_a_cell(client, job):
    client.patch(f"/api/applications/{job.id}", json={"nextStep": "x", "followUpOn": TODAY})
    row = client.patch(
        f"/api/applications/{job.id}", json={"nextStep": "", "followUpOn": ""}
    ).json()
    assert row["nextStep"] is None and row["followUpOn"] is None


def test_the_status_can_be_changed_from_the_table(client, job):
    row = client.patch(f"/api/applications/{job.id}", json={"status": "interview"}).json()
    assert row["status"] == "interview"
    assert jobs_repo.get_job(job.id).application.status == ApplicationStatus.INTERVIEW


def test_a_date_that_is_not_one_is_a_422(client, job):
    response = client.patch(f"/api/applications/{job.id}", json={"followUpOn": "Friday"})
    assert response.status_code == 422


def test_an_unknown_posting_is_a_404(client):
    init_db()
    assert client.patch("/api/applications/nope", json={"nextStep": "x"}).status_code == 404
    assert client.delete("/api/applications/nope").status_code == 404


def test_untracking_leaves_the_posting_saved(client, job):
    client.patch(f"/api/applications/{job.id}", json={"nextStep": "x"})
    assert client.delete(f"/api/applications/{job.id}").status_code == 204
    assert client.get("/api/applications").json()["rows"] == []
    assert client.get(f"/api/jobs/{job.id}").status_code == 200


def test_priorities_are_saved_and_checked(client):
    saved = client.put(
        "/api/applications/priorities",
        json={
            "weights": {"salary": 3},
            "musts": ["location"],
            "germanLevel": "good",
            "locations": ["Stuttgart", "  "],
            "workModes": ["remote", "hybrid"],
            "minSalaryEur": 60000,
            "seniorities": ["senior"],
        },
    ).json()
    assert saved["weights"]["salary"] == 3 and saved["weights"]["fit"] == 3
    assert saved["locations"] == ["Stuttgart"]
    assert client.get("/api/applications/priorities").json() == saved

    bad = client.put("/api/applications/priorities", json={"weights": {"fit": 9}})
    assert bad.status_code == 422


def test_decide_reads_the_facts_and_the_table_shows_the_verdict(client, job):
    client.post(f"/api/jobs/{job.id}/status", json={"status": "interested"})
    model = MagicMock()

    def create(**kwargs):
        if kwargs["messages"][0]["content"] == SYSTEM_PROMPT:
            return _reply(json.dumps({"german": "none", "work_mode": "remote", "seniority": "mid"}))
        return _reply(json.dumps({"score": 0.9, "verdict": "good"}))

    model.chat.completions.create.side_effect = create
    with patch("career_copilot.core.llm.get_client", return_value=model):
        decided = client.post(f"/api/applications/{job.id}/decide").json()

    assert decided["decision"]["verdict"] == "apply"
    assert decided["facts"]["workMode"] == "remote"
    assert decided["fitScore"] == 0.9
    row = client.get("/api/applications").json()["rows"][0]
    assert row["decision"]["verdict"] == "apply"
    assert {c["key"] for c in row["decision"]["criteria"]} == {
        "fit",
        "language",
        "location",
        "salary",
        "seniority",
    }


def test_without_a_cv_for_the_track_the_fit_stays_unknown_and_says_so(client):
    init_db()
    qa = jobs_repo.upsert_job(
        source="test",
        title="QA Engineer",
        company="Festo",
        description="Selenium. English.",
        profile=Profile.QA_TEST,
    )
    model = MagicMock()
    model.chat.completions.create.return_value = _reply(json.dumps({"german": "none"}))
    with patch("career_copilot.core.llm.get_client", return_value=model):
        decided = client.post(f"/api/applications/{qa.id}/decide").json()

    # No sample QA CV ships with the repository, so there is nothing to score.
    assert decided["fitScore"] is None
    assert decided["decision"]["verdict"] == "maybe"
    assert any("could not be scored" in r for r in decided["decision"]["reasons"])


def test_decide_on_an_unknown_posting_is_a_404(client):
    init_db()
    assert client.post("/api/applications/nope/decide").status_code == 404


def test_a_failed_model_call_is_a_502_with_a_readable_message(client, job):
    # The autouse guard makes every model call fail, as an outage would.
    response = client.post(f"/api/applications/{job.id}/decide")
    assert response.status_code == 502


# ------------------------------------------------------------------ added by hand


def test_an_application_made_elsewhere_can_be_added_with_just_role_and_company(client):
    response = client.post(
        "/api/applications", json={"title": "Security Engineer", "company": "Continental"}
    )

    assert response.status_code == 201, response.text
    row = response.json()
    assert (row["title"], row["company"]) == ("Security Engineer", "Continental")
    # Applied is what "I applied somewhere else" means, and today is the default day.
    assert row["status"] == "applied" and row["appliedOn"] == TODAY
    rows = client.get("/api/applications").json()["rows"]
    assert [r["jobId"] for r in rows] == [row["jobId"]]
    assert jobs_repo.get_job(row["jobId"]).source == "manual"


def test_a_hand_added_posting_keeps_its_text_link_date_and_note(client):
    row = client.post(
        "/api/applications",
        json={
            "title": "DevOps Engineer",
            "company": "Zeiss",
            "location": "Jena",
            "url": "https://careers.example.com/123",
            "description": "Kubernetes, Terraform, GitLab CI. English.",
            "status": "interview",
            "appliedOn": "2026-10-01",
            "note": "Referred by Anna",
        },
    ).json()

    assert row["status"] == "interview"
    assert row["appliedOn"] == "2026-10-01"
    assert row["note"] == "Referred by Anna"
    assert row["url"] == "https://careers.example.com/123"
    stored = jobs_repo.get_job(row["jobId"])
    assert stored.description == "Kubernetes, Terraform, GitLab CI. English."
    assert stored.profile == "devops"


def test_adding_by_hand_never_wipes_the_text_of_a_posting_already_saved(client, job):
    """The same role at the same company with no text: track the saved row as it is."""
    row = client.post(
        "/api/applications",
        json={"title": job.title, "company": job.company, "location": job.location},
    ).json()

    assert row["jobId"] == job.id
    assert jobs_repo.get_job(job.id).description == job.description
    assert jobs_repo.get_job(job.id).source == "test"


@pytest.mark.parametrize(
    "body",
    [
        {"title": "", "company": "Bosch"},
        {"title": "Engineer"},
        {"title": "Engineer", "company": "Bosch", "appliedOn": "last week"},
        {"title": "Engineer", "company": "Bosch", "url": "javascript:alert(1)"},
        {"title": "Engineer", "company": "Bosch", "status": "ghosted"},
    ],
)
def test_a_hand_added_application_is_checked(client, body):
    assert client.post("/api/applications", json=body).status_code == 422
