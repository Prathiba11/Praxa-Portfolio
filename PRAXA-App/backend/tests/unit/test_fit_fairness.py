"""The fit scorer is told to judge skills and experience, and nothing personal.

German CVs often still carry a photo, a date of birth, nationality and marital
status. The rule that none of them may count lives in the scorer's system
prompt, which every scoring call sends - the Jobs page, the agent tools and the
daily agent alike (`tests/unit/test_fit_preferences.py` pins that the prompt
sent is this one).

What a model then does with the rule cannot be proved without calling one;
this pins that the rule is there and names what it rules out, so it cannot be
edited away without a test noticing.
"""

from __future__ import annotations

import pytest

from career_copilot.tools import fit


@pytest.mark.parametrize(
    "attribute",
    [
        "photo",
        "age",
        "date of birth",
        "gender",
        "nationality",
        "marital status",
        "religion",
        "health",
    ],
)
def test_the_scorer_is_told_a_personal_attribute_is_not_evidence(attribute):
    assert attribute in fit.SYSTEM_PROMPT


def test_the_rule_covers_every_part_of_the_report():
    """Ruling it out of the number alone would let it leak into the verdict."""
    rule = fit.SYSTEM_PROMPT.split("Judge skills and experience only.", 1)[1].split("\n- ", 1)[0]
    for field in ("score", "matched", "missing", "blockers", "verdict"):
        assert f"`{field}`" in rule


def test_a_work_permit_counts_only_when_the_posting_asks_for_it():
    assert "only when the\n  posting itself asks for it" in fit.SYSTEM_PROMPT
