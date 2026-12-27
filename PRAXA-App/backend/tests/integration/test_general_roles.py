"""Roles outside the expert packs are searched for by their own words.

PRAXA's seven packs carry search vocabulary of their own. A role outside them -
"Nurse", "Marketing Manager" - becomes General, and until now nothing searched
for it: the boards were asked for the packs' tech terms (all of them, when the
account had no pack at all), and the role the person typed was never used. A
nurse got DevOps postings.

These tests use a scripted board that records every search it is asked for.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import pytest

from career_copilot.agent import daily
from career_copilot.core.types import Profile
from career_copilot.jobs.base import JobPosting
from career_copilot.jobs.sync import sync_for_account
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import roles as roles_repo
from career_copilot.storage.db import init_db


@dataclass
class _Board:
    """Records each search; answers with postings that name what was searched."""

    name: str = "fakeboard"
    searches: list[dict[str, object]] = field(default_factory=list)

    def fetch(
        self,
        *,
        limit: int = 50,
        keywords: tuple[str, ...] = (),
        profiles: tuple[Profile, ...] = (),
        category: str | None = "software-dev",
    ) -> list[JobPosting]:
        self.searches.append({"keywords": keywords, "profiles": profiles, "category": category})
        if keywords:
            return [
                JobPosting(
                    source=self.name,
                    title=f"{keywords[0]} (m/w/d)",
                    company="Klinikum Stuttgart",
                    description=f"We are hiring a {keywords[0]}.",
                    location="Stuttgart",
                    profile=None,
                )
            ]
        return [
            JobPosting(
                source=self.name,
                title="DevOps Engineer",
                company="Bosch",
                description="Kubernetes and Terraform.",
                location="Stuttgart",
                profile=Profile.DEVOPS,
            )
        ]


@pytest.fixture()
def database(isolated_settings):
    init_db()


def test_a_role_outside_the_packs_is_searched_for_by_its_own_title(database):
    board = _Board()
    report = sync_for_account(board, tracks=[], general_titles=["Nurse"], limit=10)

    assert board.searches == [{"keywords": ("Nurse",), "profiles": (), "category": None}]
    assert report.added == 1
    job = jobs_repo.search_jobs(include_unmatched=True)[0]
    assert job.title == "Nurse (m/w/d)"
    # Labelled General, so it shows under the person's own tracks.
    assert job.profile == "general"


def test_an_account_with_only_such_roles_is_not_sent_every_packs_search(database):
    """'No pack tracks' used to mean 'every pack' to the Bundesagentur source."""
    board = _Board()
    sync_for_account(board, tracks=[Profile.GENERAL], general_titles=["Nurse"], limit=10)

    assert all(search["keywords"] for search in board.searches)


def test_each_title_is_its_own_search(database):
    """A board that takes one search term would otherwise get 'Nurse Marketing Manager'."""
    board = _Board()
    sync_for_account(board, tracks=[], general_titles=["Nurse", "Marketing Manager"], limit=10)

    assert [search["keywords"] for search in board.searches] == [("Nurse",), ("Marketing Manager",)]


def test_packs_and_other_roles_are_both_searched(database):
    board = _Board()
    report = sync_for_account(
        board, tracks=[Profile.DEVOPS, Profile.GENERAL], general_titles=["Nurse"], limit=10
    )

    assert board.searches[0]["profiles"] == (Profile.DEVOPS,)
    assert board.searches[1]["keywords"] == ("Nurse",)
    assert report.added == 2


def test_words_typed_for_one_fetch_still_win(database):
    board = _Board()
    sync_for_account(
        board, tracks=[Profile.DEVOPS], general_titles=["Nurse"], limit=10, keywords=["Rust"]
    )

    assert [search["keywords"] for search in board.searches] == [("Rust",)]


def test_an_account_with_no_roles_behaves_as_before(database):
    board = _Board()
    sync_for_account(board, tracks=[Profile.DEVOPS], general_titles=[], limit=10)

    assert board.searches == [
        {"keywords": (), "profiles": (Profile.DEVOPS,), "category": "software-dev"}
    ]


def test_a_posting_a_pack_claims_keeps_its_pack(database):
    """General is only for what no pack placed."""

    class _Claimed(_Board):
        def fetch(
            self,
            *,
            limit: int = 50,
            keywords: tuple[str, ...] = (),
            profiles: tuple[Profile, ...] = (),
            category: str | None = "software-dev",
        ) -> list[JobPosting]:
            postings = super().fetch(
                limit=limit, keywords=keywords, profiles=profiles, category=category
            )
            return [replace(posting, profile=Profile.QA_TEST) for posting in postings]

    sync_for_account(_Claimed(), tracks=[], general_titles=["Test Analyst"], limit=10)
    assert jobs_repo.search_jobs(include_unmatched=True)[0].profile == "qa_test"


def test_the_role_titles_outside_the_packs_are_listed(database):
    roles_repo.add("Nurse", Profile.GENERAL)
    roles_repo.add("Platform Engineer", Profile.DEVOPS)

    assert roles_repo.general_titles() == ["Nurse"]


def test_the_daily_agent_scores_general_roles_when_there_is_a_general_cv(database):
    roles_repo.add("Nurse", Profile.GENERAL)

    tracks, why = daily._scorable_tracks()

    # The local owner falls back to the sample General CV.
    assert tracks == [Profile.GENERAL]
    assert why == ""
