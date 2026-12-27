"""The Applications page: the tracker table and "Should I apply?".

Everything here is SQL and free, except `POST /applications/{job_id}/decide`,
which may read the posting's facts (one model call, then stored) and score the
CV fit if it never was (one more). After that, a decision is recomputed from
stored values whenever it is shown - which is why changing your priorities
re-decides every row instantly and at no cost.

Edits are the person's own record, so they are taken as given: the API checks
the shape (a real date, a known status), never the content.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field, field_validator

from career_copilot.api.schemas import ApplicationStatusValue, Camel, ProfileValue
from career_copilot.core.decision import (
    CRITERIA,
    WORK_MODES,
    CriterionKey,
    Decision,
    Facts,
    GermanLevel,
    Priorities,
    Seniority,
    WorkMode,
    decide,
)
from career_copilot.core.errors import CopilotError
from career_copilot.core.logging import get_logger
from career_copilot.core.session import use_session
from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.core.usage import new_session_id
from career_copilot.jobs.base import JobPosting, classify_profile, detect_language
from career_copilot.jobs.sync import save_posting
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import study as study_repo
from career_copilot.storage import tracker
from career_copilot.storage.db import StorageError, init_db
from career_copilot.storage.models import job_fingerprint
from career_copilot.storage.owner import owned_id
from career_copilot.tools import study
from career_copilot.tools.applications import decide_job

__all__ = ["router"]

log = get_logger(__name__)

router = APIRouter(tags=["applications"], prefix="/applications")

#: Where a posting added by hand came from, on its row.
MANUAL_SOURCE = "manual"


# ------------------------------------------------------------------ shapes


class CriterionOut(Camel):
    key: CriterionKey
    label: str
    weight: int
    must: bool
    applies: bool
    score: float | None
    detail: str


class DecisionOut(Camel):
    verdict: Literal["apply", "maybe", "skip"]
    score: int | None
    known: float
    reasons: list[str]
    criteria: list[CriterionOut]


class FactsOut(Camel):
    german: GermanLevel | None
    work_mode: WorkMode | None
    city: str | None
    salary_min_eur: int | None
    salary_max_eur: int | None
    seniority: Seniority | None


class DocumentOut(Camel):
    id: str
    kind: str
    stem: str


class StudySummaryOut(Camel):
    questions: int
    best_score: int | None
    attempts: int


class RowOut(Camel):
    job_id: str
    title: str
    company: str
    location: str | None
    url: str | None
    profile: ProfileValue | None
    fit_score: float | None
    status: ApplicationStatusValue
    note: str | None
    applied_on: str | None
    next_step: str | None
    follow_up_on: str | None
    follow_up_due: str | None
    updated_at: datetime
    documents: list[DocumentOut]
    facts: FactsOut | None
    decision: DecisionOut | None
    #: Set once a study pack exists for the posting.
    study: StudySummaryOut | None = None


class PrioritiesBody(Camel):
    weights: dict[CriterionKey, int] = Field(default_factory=dict)
    musts: list[CriterionKey] = Field(default_factory=list)
    german_level: GermanLevel = "basic"
    locations: list[str] = Field(default_factory=list, max_length=10)
    work_modes: list[WorkMode] = Field(default_factory=lambda: list(WORK_MODES))
    min_salary_eur: int | None = Field(default=None, ge=0, le=1_000_000)
    seniorities: list[Seniority] = Field(default_factory=list)

    @field_validator("weights")
    @classmethod
    def _weights_in_range(cls, value: dict[CriterionKey, int]) -> dict[CriterionKey, int]:
        for key, weight in value.items():
            if not 0 <= weight <= 3:
                raise ValueError(f"weight for {key} must be 0-3")
        return value

    @field_validator("locations")
    @classmethod
    def _clean_locations(cls, value: list[str]) -> list[str]:
        return [loc.strip()[:60] for loc in value if loc.strip()]


class TrackerOut(Camel):
    today: str
    rows: list[RowOut]
    due: int
    priorities: PrioritiesBody


class UpdateBody(Camel):
    """Only the fields present are changed; an empty string clears one."""

    status: ApplicationStatusValue | None = None
    note: str | None = Field(default=None, max_length=4000)
    applied_on: str | None = None
    next_step: str | None = Field(default=None, max_length=300)
    follow_up_on: str | None = None

    @field_validator("applied_on", "follow_up_on")
    @classmethod
    def _iso_day(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return value
        try:
            return tracker.parse_day(value)
        except ValueError as exc:
            raise ValueError("use a date as YYYY-MM-DD") from exc


class ManualBody(Camel):
    """An application made somewhere else - a careers page, an email, a fair.

    Only the role and the company are required. The posting text is optional:
    without it the row is a record of the application; with it, "Should I
    apply?", the study pack and interview practice all work as for any posting.
    """

    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=1000)
    description: str | None = Field(default=None, max_length=20_000)
    status: ApplicationStatusValue = "applied"
    applied_on: str | None = None
    note: str | None = Field(default=None, max_length=4000)

    @field_validator("applied_on")
    @classmethod
    def _iso_day(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        try:
            return tracker.parse_day(value)
        except ValueError as exc:
            raise ValueError("use a date as YYYY-MM-DD") from exc

    @field_validator("url")
    @classmethod
    def _web_address(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        if not value.strip().startswith(("https://", "http://")):
            raise ValueError("a link starts with https://")
        return value.strip()


class DecideOut(Camel):
    job_id: str
    fit_score: float | None
    facts: FactsOut
    decision: DecisionOut


# ------------------------------------------------------------------ mapping


def _decision_out(decision: Decision) -> DecisionOut:
    return DecisionOut(
        verdict=decision.verdict,
        score=decision.score,
        known=round(decision.known, 3),
        reasons=decision.reasons,
        criteria=[
            CriterionOut(
                key=c.key,
                label=c.label,
                weight=c.weight,
                must=c.must,
                applies=c.applies,
                score=c.score,
                detail=c.detail,
            )
            for c in decision.criteria
        ],
    )


def _facts_out(facts: Facts) -> FactsOut:
    return FactsOut(
        german=facts.german,
        work_mode=facts.work_mode,
        city=facts.city,
        salary_min_eur=facts.salary_min_eur,
        salary_max_eur=facts.salary_max_eur,
        seniority=facts.seniority,
    )


def _priorities_out(priorities: Priorities) -> PrioritiesBody:
    return PrioritiesBody(
        weights={key: priorities.weight(key) for key in CRITERIA},
        musts=[key for key in CRITERIA if key in priorities.musts],
        german_level=priorities.german_level,
        locations=list(priorities.locations),
        work_modes=[m for m in ("remote", "hybrid", "onsite") if m in priorities.work_modes],
        min_salary_eur=priorities.min_salary_eur,
        seniorities=[s for s in ("junior", "mid", "senior", "lead") if s in priorities.seniorities],
    )


_STATUSES = frozenset(str(s) for s in ApplicationStatus)
_PROFILES = frozenset(str(p) for p in Profile)


def _profile(value: str | None) -> ProfileValue | None:
    """A posting no pack placed has no profile - a real state, not an error."""
    return Profile(value).value if value in _PROFILES else None


def _row_out(
    row: tracker.TrackedRow,
    priorities: Priorities,
    packs: dict[str, study_repo.Summary] | None = None,
) -> RowOut:
    job = row.job
    status = ApplicationStatus(row.status) if row.status in _STATUSES else None
    return RowOut(
        job_id=job.id,
        title=job.title,
        company=job.company,
        location=job.location,
        url=job.url,
        profile=_profile(job.profile),
        fit_score=job.fit_score,
        status=(status or ApplicationStatus.INTERESTED).value,
        note=row.note,
        applied_on=row.applied_on,
        next_step=row.next_step,
        follow_up_on=row.follow_up_on,
        follow_up_due=row.follow_up,
        updated_at=row.updated_at,
        documents=[DocumentOut(id=d.id, kind=d.kind, stem=d.stem) for d in row.documents],
        facts=_facts_out(row.facts) if row.facts else None,
        decision=_decision_out(decide(job.fit_score, row.facts, priorities)) if row.facts else None,
        study=_study_summary((packs or {}).get(job.id)),
    )


def _study_summary(summary: study_repo.Summary | None) -> StudySummaryOut | None:
    if summary is None:
        return None
    return StudySummaryOut(
        questions=summary.questions, best_score=summary.best_score, attempts=summary.attempts
    )


# ------------------------------------------------------------------ routes


@router.get("", response_model=TrackerOut)
def list_tracker(status: ApplicationStatusValue | None = None) -> TrackerOut:
    """Every tracked posting, most recently touched first, with its decision."""
    init_db()
    priorities = tracker.get_priorities()
    packs = study_repo.summaries()
    rows = [
        _row_out(row, priorities, packs)
        for row in tracker.list_rows(ApplicationStatus(status) if status else None)
    ]
    return TrackerOut(
        today=tracker.today().isoformat(),
        rows=rows,
        due=sum(1 for row in rows if row.follow_up_due),
        priorities=_priorities_out(priorities),
    )


@router.get("/priorities", response_model=PrioritiesBody)
def get_priorities() -> PrioritiesBody:
    init_db()
    return _priorities_out(tracker.get_priorities())


@router.put("/priorities", response_model=PrioritiesBody)
def put_priorities(payload: PrioritiesBody) -> PrioritiesBody:
    """Save what matters to you. Every decision is recomputed from it, free."""
    init_db()
    defaults = Priorities()
    saved = tracker.save_priorities(
        Priorities(
            weights={key: payload.weights.get(key, defaults.weight(key)) for key in CRITERIA},
            musts=frozenset(payload.musts),
            german_level=payload.german_level,
            locations=tuple(payload.locations),
            work_modes=frozenset(payload.work_modes),
            min_salary_eur=payload.min_salary_eur,
            seniorities=frozenset(payload.seniorities),
        )
    )
    return _priorities_out(saved)


@router.post("", response_model=RowOut, status_code=201)
def add_by_hand(payload: ManualBody) -> RowOut:
    """Track an application made outside PRAXA. No model call, nothing fetched.

    The posting row is saved the way a pasted one is, with source "manual".
    If the same role at the same company is already saved - fetched by the
    daily agent, say - and no posting text was given, that row is tracked as it
    is, so adding it by hand never overwrites a posting's real text with nothing.
    """
    init_db()
    title = payload.title.strip()
    company = payload.company.strip()
    location = (payload.location or "").strip() or None
    text = (payload.description or "").strip()

    existing = jobs_repo.get_job(owned_id(job_fingerprint(company, title, location)))
    if existing is not None and not text:
        job_id = existing.id
    else:
        description = text or f"{title} at {company}. Added by hand - no posting text."
        job_id = save_posting(
            JobPosting(
                source=MANUAL_SOURCE,
                title=title,
                company=company,
                description=description,
                location=location,
                url=payload.url,
                language=detect_language(f"{title}\n{description}"),
                profile=classify_profile(title, description),
            )
        )

    row = tracker.update(
        job_id,
        status=ApplicationStatus(payload.status),
        applied_on=payload.applied_on if payload.applied_on else tracker.KEEP,
        note=payload.note if payload.note else tracker.KEEP,
    )
    log.info("application added by hand", extra={"job_id": job_id})
    return _row_out(row, tracker.get_priorities(), study_repo.summaries())


@router.patch("/{job_id}", response_model=RowOut)
def update_row(job_id: str, payload: UpdateBody) -> RowOut:
    """Edit one row. Puts the posting on the tracker if it was not."""
    init_db()
    given = payload.model_fields_set

    def value(name: str) -> str | tracker.Keep | None:
        if name not in given:
            return tracker.KEEP
        raw = getattr(payload, name)
        return raw if raw is None else str(raw)

    try:
        row = tracker.update(
            job_id,
            status=ApplicationStatus(payload.status)
            if "status" in given and payload.status
            else tracker.KEEP,
            note=value("note"),
            applied_on=value("applied_on"),
            next_step=value("next_step"),
            follow_up_on=value("follow_up_on"),
        )
    except StorageError as exc:
        raise HTTPException(status_code=404, detail="No such posting.") from exc
    return _row_out(row, tracker.get_priorities(), study_repo.summaries())


@router.delete("/{job_id}", status_code=204)
def untrack_row(job_id: str) -> None:
    """Take a posting off the tracker. The posting itself stays saved."""
    init_db()
    if not tracker.untrack(job_id):
        raise HTTPException(status_code=404, detail="This posting is not on the tracker.")


@router.post("/{job_id}/decide", response_model=DecideOut)
def decide_one(
    job_id: str,
    refresh: bool = Query(default=False, description="Read the posting's facts again."),
) -> DecideOut:
    """Should I apply? Reads the facts and scores the fit only if not stored yet."""
    init_db()
    job = jobs_repo.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="No such posting.")
    # A model call outside any chat thread: its own session id for the ledger.
    with use_session(new_session_id()):
        try:
            decided = decide_job(job, refresh=refresh)
        except CopilotError as exc:
            log.warning("decision failed", extra={"job_id": job_id, "detail": exc.detail})
            raise HTTPException(status_code=502, detail=exc.user_message) from exc
    log.info("decision made", extra={"job_id": job_id, "verdict": decided.decision.verdict})
    return DecideOut(
        job_id=job.id,
        fit_score=decided.fit,
        facts=_facts_out(decided.facts),
        decision=_decision_out(decided.decision),
    )


# ------------------------------------------------------------------ study


class ReadingOut(Camel):
    n: int
    citation: str
    summary: str
    excerpt: str


class QuestionOut(Camel):
    """A question as the page sees it: no answer until one is sent."""

    question: str
    options: list[str]
    source: int


class StudyPackOut(Camel):
    job_id: str
    topics: list[str]
    reading: list[ReadingOut]
    quiz: list[QuestionOut]
    best_score: int | None
    attempts: int
    created_at: datetime
    #: Set when the library had nothing on the posting's topics.
    note: str | None


class AnswersIn(Camel):
    #: One per question, the index of the chosen option, or null if skipped.
    answers: list[int | None] = Field(max_length=20)


class ResultOut(Camel):
    correct: bool
    answer: int
    explanation: str


class GradedOut(Camel):
    score: int
    total: int
    results: list[ResultOut]
    best_score: int | None
    attempts: int


_NOTHING_IN_LIBRARY = (
    "The library has nothing on this posting's topics yet - it covers engineering "
    "careers - so there is no quiz rather than one made up."
)


def _pack_out(pack: study_repo.Pack) -> StudyPackOut:
    return StudyPackOut(
        job_id=pack.job_id,
        topics=pack.topics,
        reading=[
            ReadingOut(n=r.n, citation=r.citation, summary=r.summary, excerpt=r.excerpt)
            for r in pack.reading
        ],
        quiz=[
            QuestionOut(question=q.question, options=q.options, source=q.source) for q in pack.quiz
        ],
        best_score=pack.best_score,
        attempts=pack.attempts,
        created_at=pack.created_at,
        note=None if pack.reading else _NOTHING_IN_LIBRARY,
    )


@router.get("/{job_id}/study", response_model=StudyPackOut)
def get_study(job_id: str) -> StudyPackOut:
    """The stored study pack for a posting. Free."""
    init_db()
    pack = study_repo.get(job_id)
    if pack is None:
        raise HTTPException(status_code=404, detail="No study pack for this posting yet.")
    return _pack_out(pack)


@router.post("/{job_id}/study", response_model=StudyPackOut)
def build_study(job_id: str) -> StudyPackOut:
    """Build (or rebuild) the study pack. **Two model calls.**"""
    init_db()
    job = jobs_repo.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="No such posting.")
    with use_session(new_session_id()):
        try:
            pack = study.build_pack(job)
        except CopilotError as exc:
            log.warning("study pack failed", extra={"job_id": job_id, "detail": exc.detail})
            raise HTTPException(status_code=502, detail=exc.user_message) from exc
    return _pack_out(pack)


@router.post("/{job_id}/study/answers", response_model=GradedOut)
def answer_study(job_id: str, payload: AnswersIn) -> GradedOut:
    """Mark one go at the quiz and keep the best score. Free."""
    init_db()
    try:
        graded = study.grade(job_id, payload.answers)
    except CopilotError as exc:
        raise HTTPException(status_code=404, detail="No quiz for this posting.") from exc
    return GradedOut(
        score=graded.score,
        total=graded.total,
        results=[
            ResultOut(correct=correct, answer=answer, explanation=explanation)
            for correct, answer, explanation in graded.results
        ],
        best_score=graded.best_score,
        attempts=graded.attempts,
    )
