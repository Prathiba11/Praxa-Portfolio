"""Repository for study packs: one per posting, built once, quizzed many times."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from sqlalchemy import select

from career_copilot.core.logging import get_logger
from career_copilot.storage.db import StorageError, session_scope
from career_copilot.storage.models import Job, StudyPack

__all__ = [
    "Pack",
    "Question",
    "Reading",
    "Summary",
    "get",
    "job_ids_with_packs",
    "record_attempt",
    "save",
    "summaries",
]

log = get_logger(__name__)


@dataclass(frozen=True)
class Reading:
    #: The [n] a question points back to.
    n: int
    citation: str
    summary: str
    excerpt: str


@dataclass(frozen=True)
class Question:
    question: str
    options: list[str]
    #: Index into `options`. Never sent to the page before it is answered.
    answer: int
    explanation: str
    #: The reading item it was written from.
    source: int


@dataclass(frozen=True)
class Pack:
    job_id: str
    topics: list[str]
    reading: list[Reading]
    quiz: list[Question]
    best_score: int | None
    attempts: int
    created_at: datetime


def _load(row: StudyPack) -> Pack:
    reading = [Reading(**item) for item in json.loads(row.reading or "[]")]
    quiz = [Question(**item) for item in json.loads(row.quiz or "[]")]
    return Pack(
        job_id=row.job_id,
        topics=list(json.loads(row.topics or "[]")),
        reading=reading,
        quiz=quiz,
        best_score=row.best_score,
        attempts=row.attempts,
        created_at=row.created_at,
    )


def get(job_id: str) -> Pack | None:
    with session_scope() as session:
        row = session.scalar(select(StudyPack).where(StudyPack.job_id == job_id))
        return _load(row) if row else None


def save(
    job_id: str,
    *,
    topics: list[str],
    reading: list[Reading],
    quiz: list[Question],
    model: str,
) -> Pack:
    """Keep a freshly built pack, replacing any earlier one for the posting."""
    with session_scope() as session:
        if session.get(Job, job_id) is None:
            raise StorageError(f"no job stored with id {job_id!r}")
        row = session.scalar(select(StudyPack).where(StudyPack.job_id == job_id))
        if row is None:
            row = StudyPack(job_id=job_id)
            session.add(row)
        row.topics = json.dumps(topics)
        row.reading = json.dumps([asdict(item) for item in reading])
        row.quiz = json.dumps([asdict(item) for item in quiz])
        row.best_score = None
        row.attempts = 0
        row.model = model[:120]
        row.created_at = datetime.now(UTC)
        session.flush()
        pack = _load(row)
    log.info("study pack saved", extra={"job_id": job_id, "questions": len(quiz)})
    return pack


def record_attempt(job_id: str, score: int) -> Pack:
    with session_scope() as session:
        row = session.scalar(select(StudyPack).where(StudyPack.job_id == job_id))
        if row is None:
            raise StorageError(f"no study pack for {job_id!r}")
        row.attempts += 1
        row.best_score = score if row.best_score is None else max(row.best_score, score)
        session.flush()
        return _load(row)


def job_ids_with_packs() -> set[str]:
    with session_scope() as session:
        return set(session.scalars(select(StudyPack.job_id)))


@dataclass(frozen=True)
class Summary:
    questions: int
    best_score: int | None
    attempts: int


def summaries() -> dict[str, Summary]:
    """Per posting with a pack: how many questions, the best score, attempts."""
    with session_scope() as session:
        rows = session.scalars(select(StudyPack))
        return {
            row.job_id: Summary(len(json.loads(row.quiz or "[]")), row.best_score, row.attempts)
            for row in rows
        }
