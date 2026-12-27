"""Should I apply? A fixed rule, not a model's opinion.

The person says what matters to them and how much (`Priorities`); a model
reads a few facts out of the posting once (`Facts`, `tools.posting_facts`);
and this module turns the two, plus the CV fit score, into **Apply**, **Maybe**
or **Skip** with the reasons.

**Why the decision itself is not a model call.** The same reason the interview
follow-up is a threshold (`docs/project-history.md`): a rule can be tested
completely, gives the same answer every time, and can be explained line by
line. A model asked "should she apply?" gives a plausible paragraph that can
change between two clicks. Here the model only does what it is good at -
reading text - and the judgement is arithmetic the person can check.

How it decides:

1. Each criterion the person cares about scores 0 to 1, or is *unknown* when
   the posting does not say. Unknown is never counted as good or bad.
2. The known scores are averaged, weighted by the person's weights (0-3).
3. A criterion marked as a **must** that scores 0 is a deal-breaker: Skip.
4. 70 and up is Apply, 45 and up Maybe, below that Skip - then capped at
   Maybe when the CV fit is weak or unknown, when a must is unknown, or when
   less than half of what the person cares about is known.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, get_args

__all__ = [
    "APPLY_FROM",
    "CRITERIA",
    "GERMAN_LEVELS",
    "MAYBE_FROM",
    "SENIORITY_LEVELS",
    "WORK_MODES",
    "Criterion",
    "CriterionKey",
    "Decision",
    "Facts",
    "GermanLevel",
    "Priorities",
    "Seniority",
    "Verdict",
    "WorkMode",
    "decide",
]

GermanLevel = Literal["none", "basic", "good", "fluent"]
WorkMode = Literal["remote", "hybrid", "onsite"]
Seniority = Literal["junior", "mid", "senior", "lead"]
CriterionKey = Literal["fit", "language", "location", "salary", "seniority"]
Verdict = Literal["apply", "maybe", "skip"]

GERMAN_LEVELS: tuple[GermanLevel, ...] = get_args(GermanLevel)
WORK_MODES: tuple[WorkMode, ...] = get_args(WorkMode)
SENIORITY_LEVELS: tuple[Seniority, ...] = get_args(Seniority)
CRITERIA: tuple[CriterionKey, ...] = get_args(CriterionKey)

#: Weighted score (0-1) from which the verdict is Apply, and Maybe.
APPLY_FROM = 0.70
MAYBE_FROM = 0.45
#: Below this CV fit, the answer is at most Maybe however good the rest is:
#: a perfect city and salary do not make up for a CV that does not show the job.
_WEAK_FIT = 0.5
#: Below this share of the weight known, the answer is at most Maybe.
_ENOUGH_KNOWN = 0.5
#: A posting's pay this close under the minimum still scores half.
_SALARY_SLACK = 0.9

_LABELS: dict[CriterionKey, str] = {
    "fit": "CV fit",
    "language": "German",
    "location": "Place and way of working",
    "salary": "Salary",
    "seniority": "Level",
}


@dataclass(frozen=True)
class Priorities:
    """What matters to one person. The defaults are what a new account gets."""

    weights: dict[CriterionKey, int] = field(
        default_factory=lambda: {
            "fit": 3,
            "language": 2,
            "location": 2,
            "salary": 1,
            "seniority": 1,
        }
    )
    musts: frozenset[CriterionKey] = frozenset()
    german_level: GermanLevel = "basic"
    #: Cities the person would work in; empty means anywhere.
    locations: tuple[str, ...] = ()
    work_modes: frozenset[WorkMode] = frozenset(WORK_MODES)
    #: Yearly gross, euros. None means pay is not a criterion.
    min_salary_eur: int | None = None
    #: Levels the person is after; empty means any.
    seniorities: frozenset[Seniority] = frozenset()

    def weight(self, key: CriterionKey) -> int:
        return max(0, min(3, self.weights.get(key, 0)))


@dataclass(frozen=True)
class Facts:
    """What the posting says. None means it does not say."""

    german: GermanLevel | None = None
    work_mode: WorkMode | None = None
    city: str | None = None
    salary_min_eur: int | None = None
    salary_max_eur: int | None = None
    seniority: Seniority | None = None


@dataclass(frozen=True)
class Criterion:
    key: CriterionKey
    label: str
    weight: int
    must: bool
    #: False when the person has no preference here, so it does not count.
    applies: bool
    #: 0-1, or None when the posting does not say.
    score: float | None
    detail: str


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    #: The weighted score, 0-100; None when nothing was known.
    score: int | None
    #: Share of the weight that was known, 0-1.
    known: float
    reasons: list[str]
    criteria: list[Criterion]


# ------------------------------------------------------------------ criteria


def _fit(fit: float | None) -> tuple[bool, float | None, str]:
    if fit is None:
        return True, None, "Not scored against your CV yet."
    return True, fit, f"Your CV shows {round(fit * 100)}% of what it asks for."


def _language(facts: Facts, priorities: Priorities) -> tuple[bool, float | None, str]:
    required = facts.german
    if required is None:
        return True, None, "The posting does not say what German it needs."
    have = GERMAN_LEVELS.index(priorities.german_level)
    need = GERMAN_LEVELS.index(required)
    if required == "none":
        return True, 1.0, "No German needed."
    detail = f"Asks for {required} German; you have {priorities.german_level}."
    if have >= need:
        return True, 1.0, detail
    if need - have == 1:
        return True, 0.5, detail
    return True, 0.0, detail


def _city_matches(city: str, wanted: tuple[str, ...]) -> bool:
    place = city.casefold()
    return any(w.casefold() in place or place in w.casefold() for w in wanted if w.strip())


def _location(facts: Facts, priorities: Priorities) -> tuple[bool, float | None, str]:
    any_mode = priorities.work_modes >= frozenset(WORK_MODES)
    wanted = tuple(w for w in priorities.locations if w.strip())
    if any_mode and not wanted:
        return False, None, "You accept any place and way of working."

    checks: list[bool] = []
    notes: list[str] = []
    mode = facts.work_mode
    if not any_mode:
        if mode is None:
            notes.append("does not say remote, hybrid or on-site")
        else:
            checks.append(mode in priorities.work_modes)
            notes.append(f"{mode}{'' if mode in priorities.work_modes else ' (not what you want)'}")
    if wanted and mode != "remote":
        if facts.city is None:
            notes.append("no city given")
        else:
            ok = _city_matches(facts.city, wanted)
            checks.append(ok)
            notes.append(f"{facts.city}{'' if ok else ' (not one of your cities)'}")
    elif wanted and mode == "remote":
        notes.append(f"remote{', ' + facts.city if facts.city else ''}")
        checks.append(True)

    joined = "; ".join(dict.fromkeys(notes))
    detail = joined[:1].upper() + joined[1:] + "." if joined else ""
    if not checks:
        return True, None, detail or "The posting does not say where."
    return True, 1.0 if all(checks) else 0.0, detail


def _salary(facts: Facts, priorities: Priorities) -> tuple[bool, float | None, str]:
    floor = priorities.min_salary_eur
    if floor is None:
        return False, None, "You set no minimum salary."
    top = facts.salary_max_eur or facts.salary_min_eur
    if top is None:
        return True, None, "The posting gives no salary."
    shown = (
        f"{facts.salary_min_eur:,}-{facts.salary_max_eur:,} EUR"
        if facts.salary_min_eur and facts.salary_max_eur
        else f"{top:,} EUR"
    )
    detail = f"{shown} a year; your minimum is {floor:,} EUR."
    if top >= floor:
        return True, 1.0, detail
    if top >= floor * _SALARY_SLACK:
        return True, 0.5, detail
    return True, 0.0, detail


def _seniority(facts: Facts, priorities: Priorities) -> tuple[bool, float | None, str]:
    wanted = priorities.seniorities
    if not wanted:
        return False, None, "Any level is fine for you."
    level = facts.seniority
    if level is None:
        return True, None, "The posting does not say the level."
    detail = f"{level.capitalize()} role; you want {', '.join(sorted(wanted))}."
    if level in wanted:
        return True, 1.0, detail
    rank = SENIORITY_LEVELS.index(level)
    if any(abs(SENIORITY_LEVELS.index(w) - rank) == 1 for w in wanted):
        return True, 0.5, detail
    return True, 0.0, detail


def _criteria(fit: float | None, facts: Facts, priorities: Priorities) -> list[Criterion]:
    results = {
        "fit": _fit(fit),
        "language": _language(facts, priorities),
        "location": _location(facts, priorities),
        "salary": _salary(facts, priorities),
        "seniority": _seniority(facts, priorities),
    }
    out: list[Criterion] = []
    for key in CRITERIA:
        applies, score, detail = results[key]
        weight = priorities.weight(key)
        out.append(
            Criterion(
                key=key,
                label=_LABELS[key],
                weight=weight,
                must=key in priorities.musts,
                applies=applies and weight > 0,
                score=score,
                detail=detail,
            )
        )
    return out


# ------------------------------------------------------------------ decision


def _verdict_for(score: float) -> Verdict:
    if score >= APPLY_FROM:
        return "apply"
    if score >= MAYBE_FROM:
        return "maybe"
    return "skip"


def decide(fit: float | None, facts: Facts, priorities: Priorities) -> Decision:
    """Apply, Maybe or Skip, with the reasons in words."""
    criteria = _criteria(fit, facts, priorities)
    counted = [c for c in criteria if c.applies]
    known = [c for c in counted if c.score is not None]
    total_weight = sum(c.weight for c in counted)
    known_weight = sum(c.weight for c in known)
    share = known_weight / total_weight if total_weight else 0.0

    broken = [c for c in known if c.must and c.score == 0.0]
    if broken:
        reasons = [f"Deal-breaker - {c.label}: {c.detail}" for c in broken]
        return Decision("skip", _score(known), share, reasons, criteria)

    if not known_weight:
        return Decision(
            "maybe",
            None,
            0.0,
            ["Not enough is known to decide. Score the CV fit or read the facts first."],
            criteria,
        )

    weighted = sum(c.weight * (c.score or 0.0) for c in known) / known_weight
    verdict = _verdict_for(weighted)
    reasons = [f"Weighted score {round(weighted * 100)} of 100."]

    caps: list[str] = []
    fit_row = next(c for c in criteria if c.key == "fit")
    if fit_row.applies and fit_row.score is None:
        caps.append("Score your CV against it to be sure.")
    elif fit_row.applies and fit_row.score is not None and fit_row.score < _WEAK_FIT:
        caps.append("Your CV shows less than half of what it asks for.")
    for c in counted:
        if c.must and c.score is None:
            caps.append(f"Check {c.label.lower()}: the posting does not say, and it is a must.")
    if share < _ENOUGH_KNOWN:
        caps.append("Less than half of what you care about is known.")
    if verdict == "apply" and caps:
        verdict = "maybe"
    if verdict != "skip":
        reasons.extend(caps)

    strengths = [c.label for c in known if c.score == 1.0]
    weaknesses = [c.label for c in known if c.score == 0.0]
    if strengths:
        reasons.append("Good: " + ", ".join(strengths) + ".")
    if weaknesses:
        reasons.append("Against: " + ", ".join(weaknesses) + ".")
    return Decision(verdict, round(weighted * 100), share, reasons, criteria)


def _score(known: list[Criterion]) -> int | None:
    weight = sum(c.weight for c in known)
    if not weight:
        return None
    return round(sum(c.weight * (c.score or 0.0) for c in known) / weight * 100)
