"""The daily job agent: what it does, what it refuses, and what it costs whom.

The job boards are replaced by a scripted source and the model by a scripted
client behind `core.llm`, so the real steps run end to end: fetching into the
account's rows, pre-ranking, scoring through the real fit scorer and the real
one door to the model, the allowance, and the stored report.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from itertools import cycle
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient

from career_copilot.agent import daily
from career_copilot.api import auth
from career_copilot.api.app import create_app
from career_copilot.core.config import get_settings
from career_copilot.core.decision import Facts, Priorities
from career_copilot.core.types import Profile
from career_copilot.jobs.base import JobPosting, JobSourceError
from career_copilot.storage import allowance
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import resumes as resumes_repo
from career_copilot.storage import roles as roles_repo
from career_copilot.storage.db import init_db
from career_copilot.storage.owner import acting_as
from tests.api.test_auth import _PRIVATE_KEY, KID, PROJECT, _bearer, _jwk, _token

ADA_ID = "user-ada"
GRACE_ID = "user-grace"
ADA = _bearer(_token(sub=ADA_ID, email="ada@example.com"))
GRACE = _bearer(_token(sub=GRACE_ID, email="grace@example.com"))
KEY = "test-agent-key-0123456789"

CV = (
    "DevOps engineer. Kubernetes, Terraform, GitLab CI, Prometheus and Grafana "
    "monitoring, Docker, incident response, on-call, AWS."
)


def _posting(n: int, words: str) -> JobPosting:
    return JobPosting(
        source="fakeboard",
        title=f"DevOps Engineer {n}",
        company=f"Company {n}",
        description=f"We need a DevOps engineer. {words}",
        location="Stuttgart",
        profile=Profile.DEVOPS,
    )


#: Twelve postings, from closest to the CV to furthest. The agent may score ten.
POSTINGS = [
    _posting(n, words)
    for n, words in enumerate(
        [
            "Kubernetes Terraform GitLab Prometheus Grafana Docker AWS incident on-call",
            "Kubernetes Terraform GitLab Prometheus Grafana Docker",
            "Kubernetes Terraform GitLab Prometheus",
            "Kubernetes Terraform Docker",
            "Kubernetes Docker",
            "Terraform",
            "Docker",
            "Ansible Puppet",
            "Jenkins Groovy",
            "Azure Bicep",
            "Mainframe COBOL",
            "Salesforce Apex",
        ]
    )
]


class _Board:
    name = "fakeboard"

    def __init__(self, postings: list[JobPosting] | None = None, fail: bool = False) -> None:
        self.postings = POSTINGS if postings is None else postings
        self.fail = fail
        self.calls = 0

    def fetch(self, *, limit: int = 50) -> list[JobPosting]:
        self.calls += 1
        if self.fail:
            raise JobSourceError("board down")
        return self.postings[:limit]


def _scored(score: float) -> SimpleNamespace:
    content = json.dumps(
        {"score": score, "matched": ["Kubernetes"], "missing": [], "verdict": f"Fit {score}"}
    )
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=None), finish_reason="stop"
            )
        ],
        model="test/model",
        usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50, cost=0.002),
        id="gen-1",
    )


@pytest.fixture()
def board(monkeypatch) -> _Board:
    fake = _Board()
    monkeypatch.setattr(daily, "SOURCES", {"fakeboard": _Board})
    monkeypatch.setattr(daily, "get_source", lambda name: fake)
    return fake


@pytest.fixture()
def model() -> Iterator[MagicMock]:
    # Repeats for a second account; the first ten are what one run sees.
    scores = cycle([0.9, 0.8, 0.75, 0.6, 0.5, 0.4, 0.3, 0.2, 0.2, 0.1])
    client = MagicMock()
    client.chat.completions.create.side_effect = lambda **kwargs: _scored(next(scores))
    with patch("career_copilot.core.llm.get_client", return_value=client):
        yield client


@pytest.fixture()
def accounts(api_settings, monkeypatch, board, model) -> Iterator[TestClient]:
    """Sign-in on, a small allowance, the agent's key, and Ada with a CV and a role."""
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test_0123456789abcdef")
    monkeypatch.setenv("CC_DAILY_MODEL_CALLS", "3")
    monkeypatch.setenv("CC_AGENT_KEY", KEY)
    monkeypatch.setattr(auth, "_fetch_keys", lambda url: {KID: jwt.PyJWK(_jwk(_PRIVATE_KEY, KID))})
    get_settings.cache_clear()
    auth.clear_key_cache()
    init_db()
    with acting_as(ADA_ID):
        resumes_repo.save(profile=Profile.DEVOPS, text=CV, filename="ada.md", label="Ada")
        roles_repo.add("DevOps Engineer", Profile.DEVOPS)
    with TestClient(create_app()) as client:
        yield client
    auth.clear_key_cache()
    get_settings.cache_clear()


def _run(client: TestClient, headers: dict[str, str]) -> dict:
    response = client.post("/api/agent/run", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------ one run


def test_a_run_fetches_ranks_scores_ten_and_reports_the_strong_ones(accounts, model):
    run = _run(accounts, ADA)

    assert run["status"] == "done"
    assert [step["key"] for step in run["steps"]] == ["check", "fetch", "rank", "score", "report"]
    assert all(step["status"] == "done" for step in run["steps"])
    assert (run["fetched"], run["added"], run["scored"]) == (12, 12, 10)
    assert model.chat.completions.create.call_count == 10
    assert run["strong"] == 3
    assert [match["score"] for match in run["matches"]][:3] == [0.9, 0.8, 0.75]
    assert run["matches"][0]["verdict"] == "Fit 0.9"


def test_the_ten_scored_are_the_ten_closest_to_the_cv(accounts):
    """Nothing left unscored is closer to the CV than anything that was scored.

    Ties are possible - the last five postings share none of the CV's skills -
    so the property is an ordering, not two particular names.
    """
    _run(accounts, ADA)

    with acting_as(ADA_ID):
        jobs = jobs_repo.search_jobs(profile=Profile.DEVOPS, limit=50)
    closeness = {job.company: daily.overlap(CV, f"{job.title}\n{job.description}") for job in jobs}
    scored = [closeness[job.company] for job in jobs if job.fit_score is not None]
    unscored = [closeness[job.company] for job in jobs if job.fit_score is None]

    assert (len(scored), len(unscored)) == (10, 2)
    assert max(unscored) <= min(scored)
    # And the very closest posting was certainly among them.
    assert closeness["Company 0"] in scored


def test_the_agent_does_not_use_up_the_persons_own_allowance_but_its_cost_is_counted(accounts):
    _run(accounts, ADA)

    with acting_as(ADA_ID):
        today = allowance.today()
    # Ten model calls, none of them the person's: all three of theirs are left.
    assert (today.used, today.left) == (0, 3)
    # ...and the money is on the account's day, where the monthly ceiling adds it up.
    assert allowance.month_total_usd() == pytest.approx(10 * 0.002)


def test_one_run_a_day_a_second_press_spends_nothing(accounts, model, board):
    first = _run(accounts, ADA)
    second = _run(accounts, ADA)

    assert second["id"] == first["id"]
    assert model.chat.completions.create.call_count == 10
    assert board.calls == 1
    assert accounts.get("/api/agent", headers=ADA).json()["canRunNow"] is False


def test_without_a_cv_the_run_is_skipped_with_the_reason(accounts, model):
    run = _run(accounts, GRACE)

    assert run["status"] == "skipped"
    assert run["steps"] == [
        {
            "key": "check",
            "label": "Check",
            "status": "skipped",
            "detail": "No target role yet - name one on the Your CVs page.",
            "seconds": run["steps"][0]["seconds"],
        }
    ]
    assert model.chat.completions.create.call_count == 0


def test_switched_off_means_skipped_and_nothing_fetched(accounts, board, model):
    response = accounts.put("/api/agent/settings", json={"enabled": False}, headers=ADA)
    assert response.json()["enabled"] is False

    run = _run(accounts, ADA)

    assert run["status"] == "skipped"
    assert (
        run["steps"][0]["detail"]
        == "Switched off - turn it back on in the Daily job agent card, on Home or Jobs."
    )
    assert board.calls == 0
    assert model.chat.completions.create.call_count == 0


def test_a_board_that_is_down_fails_its_step_but_the_run_still_scores_what_it_has(
    accounts, board, model
):
    with acting_as(ADA_ID):
        for posting in POSTINGS[:2]:
            jobs_repo.upsert_job(
                source="earlier",
                title=posting.title,
                company=posting.company,
                description=posting.description,
                location=posting.location,
                url=None,
                posted_at=None,
                profile=Profile.DEVOPS,
                language="en",
            )
    board.fail = True

    run = _run(accounts, ADA)
    steps = {step["key"]: step for step in run["steps"]}

    assert steps["fetch"]["status"] == "failed"
    assert "fakeboard" in steps["fetch"]["detail"]
    assert steps["score"]["status"] == "done"
    assert run["scored"] == 2


def test_each_account_sees_only_its_own_run(accounts):
    _run(accounts, ADA)

    grace = accounts.get("/api/agent", headers=GRACE).json()
    assert grace["today"] is None
    assert grace["canRunNow"] is True


# ------------------------------------------------------------------ the schedule


def test_the_scheduled_run_needs_the_key(accounts, model):
    for headers in ({}, {"X-Praxa-Agent-Key": "wrong"}, ADA):
        assert accounts.post("/api/agent/scheduled-run", headers=headers).status_code == 401
    assert model.chat.completions.create.call_count == 0


def test_with_no_key_configured_the_scheduled_run_refuses_everything(accounts, monkeypatch, model):
    monkeypatch.setenv("CC_AGENT_KEY", "")
    get_settings.cache_clear()

    response = accounts.post("/api/agent/scheduled-run", headers={"X-Praxa-Agent-Key": ""})
    assert response.status_code == 503
    assert model.chat.completions.create.call_count == 0


def test_the_scheduled_run_does_every_account_with_a_cv_once(accounts, model):
    with acting_as(GRACE_ID):
        resumes_repo.save(profile=Profile.DEVOPS, text=CV, filename="g.md", label="Grace")

    first = accounts.post("/api/agent/scheduled-run", headers={"X-Praxa-Agent-Key": KEY})
    again = accounts.post("/api/agent/scheduled-run", headers={"X-Praxa-Agent-Key": KEY})

    assert first.json() == {"ran": 2, "remaining": 0}
    assert again.json() == {"ran": 0, "remaining": 0}
    for headers in (ADA, GRACE):
        today = accounts.get("/api/agent", headers=headers).json()["today"]
        assert today["trigger"] == "schedule"
        assert today["status"] == "done"


def test_the_time_budget_stops_between_accounts_and_the_next_call_carries_on(accounts):
    with acting_as(GRACE_ID):
        resumes_repo.save(profile=Profile.DEVOPS, text=CV, filename="g.md", label="Grace")

    first = daily.run_due(time_budget_seconds=0.0)
    second = daily.run_due(time_budget_seconds=0.0)
    third = daily.run_due(time_budget_seconds=0.0)

    assert (first.ran, first.remaining) == (1, 1)
    assert (second.ran, second.remaining) == (1, 0)
    assert (third.ran, third.remaining) == (0, 0)


# ------------------------------------------------------------------ the sieve


def test_pre_ranking_prefers_shared_vocabulary_and_does_not_reward_length():
    close = "Kubernetes Terraform Prometheus Grafana"
    padded = close + " " + " ".join(f"filler{n}" for n in range(200))

    assert daily.overlap(CV, close) > daily.overlap(CV, "Kubernetes")
    assert daily.overlap(CV, close) > daily.overlap(CV, padded)
    assert daily.overlap(CV, "") == 0.0


# ------------------------------------------------------------------ priorities


def _priorities(client: TestClient, headers: dict[str, str], **body) -> None:
    response = client.put("/api/applications/priorities", headers=headers, json=body)
    assert response.status_code == 200, response.text


def test_a_posting_that_clearly_breaks_a_must_is_not_scored(accounts, model):
    """Every posting is in Stuttgart; Ada will only work in Berlin, and it is a must."""
    _priorities(accounts, ADA, musts=["location"], locations=["Berlin"])

    run = _run(accounts, ADA)

    assert model.chat.completions.create.call_count == 0
    rank = next(step for step in run["steps"] if step["key"] == "rank")
    assert "12 left out" in rank["detail"]
    assert run["scored"] == 0


def test_the_same_place_without_the_must_is_scored_and_flagged(accounts, model):
    _priorities(accounts, ADA, locations=["Berlin"])

    run = _run(accounts, ADA)

    assert run["scored"] == 10
    assert all(match["flags"] for match in run["matches"])
    assert "Stuttgart" in run["matches"][0]["flags"][0]
    report = next(step for step in run["steps"] if step["key"] == "report")
    assert "go against something in your priorities" in report["detail"]


def test_with_default_priorities_nothing_is_left_out_or_flagged(accounts, model):
    run = _run(accounts, ADA)

    assert run["scored"] == 10
    assert all(match["flags"] == [] for match in run["matches"])


def test_a_board_city_is_not_a_clear_break_when_the_posting_offers_remote_work():
    job = SimpleNamespace(
        source="fakeboard",
        title="DevOps Engineer",
        description="Hybrid, two days of home office a week.",
        location="Stuttgart",
    )
    must = Priorities(musts=frozenset({"location"}), locations=("Berlin",))

    facts = daily.known_facts(job, None)

    assert facts.city is None
    assert daily.broken_musts(None, facts, must) == []


def test_remotive_is_remote_and_facts_already_read_win():
    remotive = SimpleNamespace(source="remotive", title="SRE", description="", location="Europe")
    assert daily.known_facts(remotive, None).work_mode == "remote"

    read = Facts(city="Munich", work_mode="onsite")
    assert daily.known_facts(remotive, read) is read


def test_a_run_stored_before_flags_existed_still_reads():
    stored = SimpleNamespace(
        matches=json.dumps(
            [{"job_id": "j", "title": "t", "company": "c", "score": 0.8, "verdict": "v"}]
        )
    )
    assert daily.matches_of(stored)[0].flags == ()


# ------------------------------------------------------------------ a first day


def test_a_run_that_stopped_at_the_check_does_not_use_up_the_day(accounts, model):
    """Grace signs up, presses Run now before naming a role, then adds role and CV.

    The first run did nothing, so it is no reason to wait until tomorrow: Run
    now is offered again and the second press does the real run, in the same
    row - still one run a day.
    """
    first = _run(accounts, GRACE)
    assert first["status"] == "skipped"
    assert accounts.get("/api/agent", headers=GRACE).json()["canRunNow"] is True

    with acting_as(GRACE_ID):
        resumes_repo.save(profile=Profile.DEVOPS, text=CV, filename="g.md", label="Grace")
        roles_repo.add("DevOps Engineer", Profile.DEVOPS)
    second = _run(accounts, GRACE)

    assert second["id"] == first["id"]
    assert second["status"] == "done"
    assert second["scored"] == 10
    assert accounts.get("/api/agent", headers=GRACE).json()["canRunNow"] is False


def test_the_schedule_tries_again_an_account_whose_run_stopped_at_the_check(accounts, model):
    accounts.put("/api/agent/settings", headers=ADA, json={"enabled": False})
    assert _run(accounts, ADA)["status"] == "skipped"
    assert ADA_ID in daily.owners_due()

    accounts.put("/api/agent/settings", headers=ADA, json={"enabled": True})
    assert _run(accounts, ADA)["status"] == "done"
    assert ADA_ID not in daily.owners_due()


def test_a_cv_uploaded_before_the_role_is_used_for_it(accounts, model):
    """The CV went on the General shelf - the only place for it with no role -
    and the role then took a pack. The role's postings are scored against it."""
    with acting_as(GRACE_ID):
        resumes_repo.save(profile=Profile.GENERAL, text=CV, filename="g.md", label="Grace")
        roles_repo.add("DevOps Engineer", Profile.DEVOPS)

    run = _run(accounts, GRACE)

    assert run["status"] == "done"
    check = run["steps"][0]
    assert check["status"] == "done"
    assert "DevOps (using your General CV)" in check["detail"]
    assert run["scored"] == 10
