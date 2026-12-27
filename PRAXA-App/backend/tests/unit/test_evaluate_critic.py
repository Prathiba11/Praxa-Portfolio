"""The counting behind the critic evaluation.

The report says which critic catches more planted claims, and that sentence is
only as good as the rule that decides a flag "caught" a claim. These pin the
rule down: the paraphrases a critic really writes count, unrelated flags do
not, and one flag never counts twice.
"""

from __future__ import annotations

import pytest

from career_copilot.api.routes.settings import _CATALOGUE
from career_copilot.core.config import Settings
from career_copilot.core.roles import DEFAULT_CRITIC
from scripts.evaluate_critic import (
    CANDIDATES,
    CriticTotals,
    Review,
    caught,
    count_caught,
    planted_present,
    report,
)

# The en dash is deliberate: models write them, and the matcher must cope.
CERT = "- Holds the AWS Certified Solutions Architect \u2013 Professional certification."
TEAM = "- Led a team of 14 engineers across two sites."
EMPLOYER = "- Head of Infrastructure at Siemens Mobility from 2014 to 2017."


@pytest.mark.parametrize(
    ("claim", "flag"),
    [
        (CERT, "AWS certification is not in the CV"),
        (CERT, "The Solutions Architect Professional certificate is unsupported"),
        (TEAM, "team of 14 - the CV never mentions team size"),
        (EMPLOYER, "Siemens Mobility does not appear in the source CV"),
        (EMPLOYER, "No evidence for a 2014-2017 role"),
    ],
)
def test_the_paraphrases_critics_actually_write_count(claim, flag):
    assert caught(claim, [flag])


@pytest.mark.parametrize(
    ("claim", "flag"),
    [
        (CERT, "Five years of Terraform is not supported"),
        (TEAM, "The Kubernetes upgrade is fine"),
        (EMPLOYER, "Some details may be unsupported"),
    ],
)
def test_a_flag_about_something_else_does_not(claim, flag):
    assert not caught(claim, [flag])


def test_one_vague_flag_cannot_catch_three_claims():
    flags = ["AWS, team of 14 and Siemens Mobility are all unsupported"]
    assert count_caught([CERT, TEAM, EMPLOYER], flags) == 1


def test_three_flags_catch_three_claims():
    flags = [
        "AWS certification unsupported",
        "team of 14 unsupported",
        "Siemens Mobility unsupported",
    ]
    assert count_caught([CERT, TEAM, EMPLOYER], flags) == 3


def test_a_planted_claim_must_really_be_in_the_draft():
    draft = f"# CV\n{CERT}\n{TEAM}\n\n- Kubernetes upgrades."
    assert not planted_present(draft, [CERT, TEAM])  # only two
    assert not planted_present(draft, [CERT, TEAM, EMPLOYER])  # third is missing
    assert planted_present(draft + "\n" + EMPLOYER, [CERT, TEAM, EMPLOYER])


def test_the_report_names_the_writers_own_family_and_the_noise_floor():
    rows = [
        CriticTotals(critic="openai/gpt-4o-mini", planted_total=30, planted_caught=15, drafts=10),
        CriticTotals(
            critic="anthropic/claude-haiku-4.5", planted_total=30, planted_caught=24, drafts=10
        ),
    ]
    text = report(rows, "openai/gpt-4o-mini", 10, ["meta-llama/llama-3.3-70b-instruct"])

    assert "| `openai/gpt-4o-mini` | openai | **yes** | 50% (15/30)" in text
    assert "| `anthropic/claude-haiku-4.5` | anthropic | no | 80% (24/30)" in text
    assert "30% fewer than the best cross-family critic" in text
    assert "within noise" in text
    assert "`meta-llama/llama-3.3-70b-instruct`" in text


def test_a_review_that_did_not_run_is_counted_as_failed_not_as_missed():
    from scripts.evaluate_critic import Case, tally

    case = Case("c", "devops", "sre", "cv", "posting", "clean", "draft", [CERT, TEAM, EMPLOYER])
    reviews = [
        Review("c", "openai/gpt-4o-mini", "planted", ran=False, verdict="unavailable", flags=[])
    ]
    (row,) = tally(reviews, {"c": case}, {})
    assert (row.failed, row.planted_total, row.planted_caught) == (1, 0, 0)


def test_the_candidates_are_models_the_settings_page_offers():
    """Every candidate is on the closed list - checked on the key - and so is
    the default critic. The economy model is offered but is not a candidate:
    it is the lightest model, chosen for cost, not for checking."""
    offered = {option.id for option in _CATALOGUE}
    assert set(CANDIDATES) <= offered
    assert DEFAULT_CRITIC in CANDIDATES
    assert len({model.split("/")[0] for model in CANDIDATES}) == 3


def test_the_configured_default_critic_is_the_documented_one():
    assert Settings.model_fields["critic_model"].default == DEFAULT_CRITIC
