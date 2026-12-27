"""The application tracker: one row per posting you are pursuing.

A row is a saved job with an `Application` (its status and note), the
tracker's own columns (`TrackerEntry`: applied on, next step, follow up on),
the documents approved for it, and - once read - what the posting says about
language, place, pay and level (`JobFacts`), which is what the "Should I
apply?" decision works from (`core.decision`).

Everything here is SQL and free. The two things that cost a model call - the
fit score and reading the facts - are made elsewhere and only stored here.

**Nothing is inferred about what the person did.** A row appears when they
mark a job (any status) or approve a document for it; a date is set when they
or the agent, on their word, set it. The one automatic value is "applied on":
moving a job to *applied* with no date records today, because that is what
the click means.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import Enum
from typing import Final, cast

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from career_copilot.core.decision import (
    CRITERIA,
    GERMAN_LEVELS,
    SENIORITY_LEVELS,
    WORK_MODES,
    CriterionKey,
    Facts,
    Priorities,
)
from career_copilot.core.logging import get_logger
from career_copilot.core.types import ApplicationStatus
from career_copilot.storage.db import StorageError, session_scope
from career_copilot.storage.models import (
    Application,
    DecisionPriorities,
    Job,
    JobFacts,
    SavedDocument,
    TrackerEntry,
)

__all__ = [
    "CLOSED",
    "FOLLOW_UP_AFTER_DAYS",
    "KEEP",
    "DocumentRef",
    "Keep",
    "TrackedRow",
    "ensure_tracked",
    "facts_by_job",
    "follow_up_reason",
    "get_facts",
    "get_priorities",
    "get_row",
    "list_rows",
    "parse_day",
    "record_applied",
    "save_facts",
    "save_priorities",
    "today",
    "track_in",
    "untrack",
    "update",
]

log = get_logger(__name__)

#: Applied this many days ago with no news and no follow-up date set: due.
FOLLOW_UP_AFTER_DAYS = 10
#: Statuses with nothing left to follow up.
CLOSED: Final = frozenset({ApplicationStatus.REJECTED, ApplicationStatus.WITHDRAWN})


class Keep(Enum):
    """'Not given' - distinct from None, which clears a field."""

    KEEP = "keep"


KEEP: Final = Keep.KEEP


def today() -> date:
    return datetime.now(UTC).date()


def parse_day(value: str) -> str:
    """An ISO day, checked. Raises ValueError for anything else."""
    return date.fromisoformat(value.strip()).isoformat()


@dataclass(frozen=True)
class DocumentRef:
    id: str
    kind: str
    stem: str


@dataclass(frozen=True)
class TrackedRow:
    job: Job
    status: str
    note: str | None
    applied_on: str | None
    next_step: str | None
    follow_up_on: str | None
    updated_at: datetime
    documents: list[DocumentRef]
    facts: Facts | None

    @property
    def follow_up(self) -> str | None:
        return follow_up_reason(self.status, self.applied_on, self.follow_up_on, today())


def follow_up_reason(
    status: str, applied_on: str | None, follow_up_on: str | None, on: date
) -> str | None:
    """Why this application wants a nudge today, or None.

    A date the person set wins. Without one, an application that has sat at
    *applied* for `FOLLOW_UP_AFTER_DAYS` is due - the usual point at which a
    polite follow-up is expected rather than pushy.
    """
    if status in CLOSED:
        return None
    if follow_up_on:
        due = date.fromisoformat(follow_up_on)
        if due > on:
            return None
        late = (on - due).days
        return "Follow up today." if late == 0 else f"Follow-up was due {late} day(s) ago."
    if status == ApplicationStatus.APPLIED and applied_on:
        waited = (on - date.fromisoformat(applied_on)).days
        if waited >= FOLLOW_UP_AFTER_DAYS:
            return f"Applied {waited} days ago and no news yet."
    return None


# ------------------------------------------------------------------ rows


def _application(session: Session, job_id: str) -> Application | None:
    return session.scalar(select(Application).where(Application.job_id == job_id))


def _entry(session: Session, job_id: str) -> TrackerEntry | None:
    return session.scalar(select(TrackerEntry).where(TrackerEntry.job_id == job_id))


def _ensure(session: Session, job_id: str) -> Application:
    if session.get(Job, job_id) is None:
        raise StorageError(f"no job stored with id {job_id!r}")
    application = _application(session, job_id)
    if application is None:
        application = Application(job_id=job_id, status=str(ApplicationStatus.INTERESTED))
        session.add(application)
        session.flush()
    return application


def ensure_tracked(job_id: str) -> None:
    """Put a posting on the tracker as *interested*, unless it is there already."""
    with session_scope() as session:
        _ensure(session, job_id)


def track_in(session: Session, job_id: str) -> None:
    """Inside a caller's transaction: put the job on the tracker if it is not.

    Used when a document is approved for a posting - tailoring a CV for a job
    is the clearest sign there is that you are pursuing it.
    """
    if session.get(Job, job_id) is not None and _application(session, job_id) is None:
        session.add(Application(job_id=job_id, status=str(ApplicationStatus.INTERESTED)))


def record_applied(session: Session, job_id: str) -> None:
    """Called when a job moves to *applied*: today, unless a date is already set."""
    entry = _entry(session, job_id)
    if entry is None:
        session.add(TrackerEntry(job_id=job_id, applied_on=today().isoformat()))
    elif not entry.applied_on:
        entry.applied_on = today().isoformat()


def update(
    job_id: str,
    *,
    status: ApplicationStatus | Keep = KEEP,
    note: str | Keep | None = KEEP,
    add_note: str | None = None,
    applied_on: str | Keep | None = KEEP,
    next_step: str | Keep | None = KEEP,
    follow_up_on: str | Keep | None = KEEP,
) -> TrackedRow:
    """Change what was given, leave the rest. Puts the job on the tracker if needed.

    `note` replaces the note; `add_note` appends a dated line to it, which is
    what the agent uses, so a remark from today never overwrites last week's.
    """
    with session_scope() as session:
        application = _ensure(session, job_id)
        if not isinstance(status, Keep):
            application.status = str(status)
            if status == ApplicationStatus.APPLIED and isinstance(applied_on, Keep):
                record_applied(session, job_id)
        if not isinstance(note, Keep):
            application.note = (note or "").strip() or None
        if add_note and add_note.strip():
            line = f"{today().isoformat()}: {add_note.strip()}"
            application.note = f"{application.note}\n{line}" if application.note else line

        changes = {
            "applied_on": applied_on,
            "next_step": next_step,
            "follow_up_on": follow_up_on,
        }
        given = {k: v for k, v in changes.items() if not isinstance(v, Keep)}
        if given:
            entry = _entry(session, job_id)
            if entry is None:
                entry = TrackerEntry(job_id=job_id)
                session.add(entry)
            for name, value in given.items():
                cleaned = (value or "").strip() or None
                if cleaned is not None and name != "next_step":
                    cleaned = parse_day(cleaned)
                setattr(entry, name, cleaned[:300] if cleaned else None)
        session.flush()
    log.info("tracker updated", extra={"job_id": job_id})
    row = get_row(job_id)
    if row is None:
        raise StorageError(f"tracker row for {job_id!r} vanished")
    return row


def untrack(job_id: str) -> bool:
    """Take a posting off the tracker. The posting itself stays saved."""
    with session_scope() as session:
        session.execute(delete(TrackerEntry).where(TrackerEntry.job_id == job_id))
        result = session.execute(delete(Application).where(Application.job_id == job_id))
        return int(getattr(result, "rowcount", 0) or 0) > 0


def _rows(session: Session, applications: Sequence[Application]) -> list[TrackedRow]:
    ids = [a.job_id for a in applications]
    if not ids:
        return []
    entries = {
        e.job_id: e
        for e in session.scalars(select(TrackerEntry).where(TrackerEntry.job_id.in_(ids)))
    }
    facts = {f.job_id: f for f in session.scalars(select(JobFacts).where(JobFacts.job_id.in_(ids)))}
    documents: dict[str, list[DocumentRef]] = {}
    for doc in session.scalars(
        select(SavedDocument)
        .where(SavedDocument.job_id.in_(ids))
        .order_by(SavedDocument.created_at.desc())
    ):
        if doc.job_id:
            documents.setdefault(doc.job_id, []).append(DocumentRef(doc.id, doc.kind, doc.stem))
    rows: list[TrackedRow] = []
    for application in applications:
        entry = entries.get(application.job_id)
        stored = facts.get(application.job_id)
        session.expunge(application.job)
        rows.append(
            TrackedRow(
                job=application.job,
                status=application.status,
                note=application.note,
                applied_on=entry.applied_on if entry else None,
                next_step=entry.next_step if entry else None,
                follow_up_on=entry.follow_up_on if entry else None,
                updated_at=max(application.updated_at, entry.updated_at)
                if entry
                else application.updated_at,
                documents=documents.get(application.job_id, []),
                facts=_to_facts(stored) if stored else None,
            )
        )
    return rows


def list_rows(status: ApplicationStatus | None = None) -> list[TrackedRow]:
    """Every tracked posting, most recently touched first."""
    with session_scope() as session:
        statement = select(Application).options(selectinload(Application.job))
        if status:
            statement = statement.where(Application.status == str(status))
        rows = _rows(session, list(session.scalars(statement)))
    return sorted(rows, key=lambda row: row.updated_at, reverse=True)


def get_row(job_id: str) -> TrackedRow | None:
    with session_scope() as session:
        application = session.scalar(
            select(Application)
            .options(selectinload(Application.job))
            .where(Application.job_id == job_id)
        )
        if application is None:
            return None
        rows = _rows(session, [application])
    return rows[0]


# ------------------------------------------------------------------ facts


def _one_of[T: str](value: str | None, allowed: Sequence[T]) -> T | None:
    return cast(T, value) if value in allowed else None


def _to_facts(row: JobFacts) -> Facts:
    return Facts(
        german=_one_of(row.german, GERMAN_LEVELS),
        work_mode=_one_of(row.work_mode, WORK_MODES),
        city=row.city,
        salary_min_eur=row.salary_min_eur,
        salary_max_eur=row.salary_max_eur,
        seniority=_one_of(row.seniority, SENIORITY_LEVELS),
    )


def get_facts(job_id: str) -> Facts | None:
    with session_scope() as session:
        row = session.scalar(select(JobFacts).where(JobFacts.job_id == job_id))
        return _to_facts(row) if row else None


def facts_by_job(job_ids: Sequence[str]) -> dict[str, Facts]:
    """The stored facts of many postings in one query; postings never read are absent."""
    if not job_ids:
        return {}
    with session_scope() as session:
        rows = session.scalars(select(JobFacts).where(JobFacts.job_id.in_(list(job_ids))))
        return {row.job_id: _to_facts(row) for row in rows}


def save_facts(job_id: str, facts: Facts, *, model: str) -> None:
    with session_scope() as session:
        if session.get(Job, job_id) is None:
            raise StorageError(f"no job stored with id {job_id!r}")
        row = session.scalar(select(JobFacts).where(JobFacts.job_id == job_id))
        if row is None:
            row = JobFacts(job_id=job_id)
            session.add(row)
        row.german = facts.german or "unknown"
        row.work_mode = facts.work_mode or "unknown"
        row.city = (facts.city or "")[:120] or None
        row.salary_min_eur = facts.salary_min_eur
        row.salary_max_eur = facts.salary_max_eur
        row.seniority = facts.seniority or "unknown"
        row.model = model[:120]
        row.extracted_at = datetime.now(UTC)


# ------------------------------------------------------------------ priorities


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _weights(row: DecisionPriorities) -> dict[CriterionKey, int]:
    return {
        "fit": row.weight_fit,
        "language": row.weight_language,
        "location": row.weight_location,
        "salary": row.weight_salary,
        "seniority": row.weight_seniority,
    }


def get_priorities() -> Priorities:
    """The account's priorities, or the defaults when it never saved any."""
    with session_scope() as session:
        row = session.scalar(select(DecisionPriorities))
        if row is None:
            return Priorities()
        musts = frozenset(k for k in _split(row.musts) if k in CRITERIA)
        modes = frozenset(m for m in _split(row.work_modes) if m in WORK_MODES)
        levels = frozenset(s for s in _split(row.seniorities) if s in SENIORITY_LEVELS)
        german = _one_of(row.german_level, GERMAN_LEVELS) or "basic"
        return Priorities(
            weights=_weights(row),
            musts=musts,
            german_level=german,
            locations=tuple(_split(row.locations)),
            work_modes=modes,
            min_salary_eur=row.min_salary_eur,
            seniorities=levels,
        )


def save_priorities(priorities: Priorities) -> Priorities:
    with session_scope() as session:
        row = session.scalar(select(DecisionPriorities))
        if row is None:
            row = DecisionPriorities()
            session.add(row)
        weights = {key: priorities.weight(key) for key in CRITERIA}
        row.weight_fit = weights["fit"]
        row.weight_language = weights["language"]
        row.weight_location = weights["location"]
        row.weight_salary = weights["salary"]
        row.weight_seniority = weights["seniority"]
        row.musts = ",".join(k for k in CRITERIA if k in priorities.musts)
        row.german_level = priorities.german_level
        row.locations = ",".join(loc.replace(",", " ").strip() for loc in priorities.locations)[
            :300
        ]
        row.work_modes = ",".join(m for m in WORK_MODES if m in priorities.work_modes)
        row.min_salary_eur = priorities.min_salary_eur
        row.seniorities = ",".join(s for s in SENIORITY_LEVELS if s in priorities.seniorities)
    log.info("decision priorities saved")
    return get_priorities()
