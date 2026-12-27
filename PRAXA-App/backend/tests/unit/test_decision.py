"""The "Should I apply?" rule (`core.decision`), case by case.

A fixed rule is only worth having if every branch of it is pinned. These tests
are the specification: what each criterion scores, what unknown means, when a
must is a deal-breaker, and when Apply is capped at Maybe.
"""

from __future__ import annotations

from career_copilot.core.decision import Facts, Priorities, decide

EVERYTHING_KNOWN = Facts(
    german="good",
    work_mode="hybrid",
    city="Stuttgart",
    salary_min_eur=60_000,
    salary_max_eur=75_000,
    seniority="senior",
)
CARES = Priorities(
    german_level="good",
    locations=("Stuttgart",),
    work_modes=frozenset({"remote", "hybrid"}),
    min_salary_eur=65_000,
    seniorities=frozenset({"senior"}),
)


def _criterion(decision, key):
    return next(c for c in decision.criteria if c.key == key)


# ------------------------------------------------------------------ verdicts


def test_a_good_fit_that_meets_everything_is_apply():
    decision = decide(0.85, EVERYTHING_KNOWN, CARES)
    assert decision.verdict == "apply"
    assert decision.score is not None and decision.score >= 90
    assert decision.known == 1.0


def test_a_poor_match_on_everything_is_skip():
    facts = Facts(german="fluent", work_mode="onsite", city="Hamburg", seniority="junior")
    decision = decide(0.2, facts, Priorities(german_level="none", locations=("Stuttgart",)))
    assert decision.verdict == "skip"


def test_the_middle_is_maybe():
    facts = Facts(german="fluent", work_mode="hybrid", city="Stuttgart")
    decision = decide(0.7, facts, Priorities(german_level="good", locations=("Stuttgart",)))
    # fit 0.7 x 3 + German (one level short) 0.5 x 2 + place 1 x 2, over 7.
    assert decision.score == round((0.7 * 3 + 0.5 * 2 + 1.0 * 2) / 7 * 100)
    assert decision.verdict == "apply"
    weaker = decide(0.5, facts, Priorities(german_level="basic", locations=("Stuttgart",)))
    assert weaker.verdict == "maybe"


# ------------------------------------------------------------------ musts


def test_a_failed_must_is_a_deal_breaker_whatever_the_rest_says():
    must_remote = Priorities(work_modes=frozenset({"remote"}), musts=frozenset({"location"}))
    decision = decide(0.95, Facts(work_mode="onsite", german="none"), must_remote)
    assert decision.verdict == "skip"
    assert decision.reasons[0].startswith("Deal-breaker - Place and way of working")


def test_the_same_miss_without_must_only_lowers_the_score():
    remote_please = Priorities(work_modes=frozenset({"remote"}))
    decision = decide(0.95, Facts(work_mode="onsite", german="none"), remote_please)
    assert decision.verdict != "skip"


def test_an_unknown_must_caps_apply_at_maybe():
    must_pay = Priorities(min_salary_eur=60_000, musts=frozenset({"salary"}))
    decision = decide(0.9, Facts(german="none"), must_pay)
    assert decision.verdict == "maybe"
    assert any("salary" in reason.lower() and "must" in reason for reason in decision.reasons)


# ------------------------------------------------------------------ caps


def test_a_weak_cv_fit_is_never_apply():
    """A perfect city and salary do not make up for a CV that does not show the job."""
    decision = decide(0.4, EVERYTHING_KNOWN, CARES)
    assert decision.verdict == "maybe"
    assert any("less than half" in reason for reason in decision.reasons)


def test_an_unscored_fit_is_never_apply():
    decision = decide(None, EVERYTHING_KNOWN, CARES)
    assert decision.verdict == "maybe"
    assert _criterion(decision, "fit").score is None


def test_little_known_caps_at_maybe():
    decision = decide(0.9, Facts(), CARES)
    # Only the fit (3 of 9) is known.
    assert abs(decision.known - 3 / 9) < 1e-9
    assert decision.verdict == "maybe"


def test_nothing_known_says_so():
    decision = decide(None, Facts(), Priorities())
    assert decision.verdict == "maybe"
    assert decision.score is None
    assert "Not enough is known" in decision.reasons[0]


# ------------------------------------------------------------------ criteria


def test_unknown_is_neither_good_nor_bad():
    """The posting not saying is left out of the average, not scored 0 or 1."""
    with_city = decide(0.8, Facts(german="none", city="Stuttgart", work_mode="hybrid"), CARES)
    no_pay = _criterion(with_city, "salary")
    assert no_pay.applies and no_pay.score is None


def test_german_one_level_short_scores_half_and_two_short_nothing():
    have_basic = Priorities(german_level="basic")
    assert _criterion(decide(0.8, Facts(german="good"), have_basic), "language").score == 0.5
    assert _criterion(decide(0.8, Facts(german="fluent"), have_basic), "language").score == 0.0
    assert _criterion(decide(0.8, Facts(german="none"), have_basic), "language").score == 1.0


def test_a_remote_job_is_not_held_to_your_cities():
    facts = Facts(work_mode="remote", city="Berlin")
    priorities = Priorities(locations=("Stuttgart",), work_modes=frozenset({"remote", "hybrid"}))
    assert _criterion(decide(0.8, facts, priorities), "location").score == 1.0


def test_a_city_matches_in_either_direction_and_any_case():
    priorities = Priorities(locations=("stuttgart",))
    facts = Facts(work_mode="onsite", city="Stuttgart-Vaihingen")
    assert _criterion(decide(0.8, facts, priorities), "location").score == 1.0


def test_no_location_preference_means_location_does_not_count():
    criterion = _criterion(decide(0.8, EVERYTHING_KNOWN, Priorities()), "location")
    assert not criterion.applies


def test_salary_just_under_the_minimum_scores_half():
    priorities = Priorities(min_salary_eur=70_000)
    close = Facts(salary_min_eur=60_000, salary_max_eur=65_000)
    far = Facts(salary_min_eur=40_000, salary_max_eur=45_000)
    assert _criterion(decide(0.8, close, priorities), "salary").score == 0.5
    assert _criterion(decide(0.8, far, priorities), "salary").score == 0.0


def test_a_neighbouring_level_scores_half():
    priorities = Priorities(seniorities=frozenset({"senior"}))
    assert _criterion(decide(0.8, Facts(seniority="mid"), priorities), "seniority").score == 0.5
    assert _criterion(decide(0.8, Facts(seniority="junior"), priorities), "seniority").score == 0.0


def test_a_weight_of_zero_takes_a_criterion_out():
    ignore_fit = Priorities(
        weights={"fit": 0, "language": 2, "location": 2, "salary": 1, "seniority": 1}
    )
    decision = decide(0.1, Facts(german="none"), ignore_fit)
    # The person said the fit does not matter to them, so a weak one is not held
    # against the posting - German, the one thing they do weigh, is met.
    assert not _criterion(decision, "fit").applies
    assert decision.verdict == "apply"


def test_the_same_inputs_always_give_the_same_answer():
    first = decide(0.75, EVERYTHING_KNOWN, CARES)
    assert all(decide(0.75, EVERYTHING_KNOWN, CARES) == first for _ in range(5))
