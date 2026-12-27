"""Repository for CVs and their searchable passages.

Rows only. Turning a CV into passages and vectors is `rag.personal`; turning
an upload into text is `documents.extract`. Every function here runs inside
`session_scope`, so every read and write is the current account's alone.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from career_copilot.core.logging import get_logger
from career_copilot.core.types import Profile
from career_copilot.storage.db import session_scope
from career_copilot.storage.models import Resume, ResumeChunk

__all__ = [
    "ChunkRow",
    "all_chunks",
    "delete",
    "get",
    "label_for",
    "latest_for",
    "list_resumes",
    "replace_chunks",
    "save",
    "slug_for",
]

log = get_logger(__name__)

_HEADING = re.compile(r"^#\s+(.+?)\s*$", re.M)

#: A passage ready to store: index, text, section heading, vector, model name.
ChunkRow = tuple[int, str, str | None, bytes, str]


def label_for(text: str, fallback: str) -> str:
    """The document's first `#` heading - usually the person's name - or `fallback`."""
    match = _HEADING.search(text)
    if match is None:
        return fallback
    return match.group(1).strip()[:60] or fallback


def slug_for(profile: Profile, text: str) -> str:
    """What tells two CVs of one profile apart.

    A tracked profile holds one CV, so its slug is the profile itself and an
    upload replaces it. The General shelf holds several, named after their
    own heading - uploading the same CV twice replaces it rather than adding
    a copy nobody can tell from the first.
    """
    if profile is not Profile.GENERAL:
        return str(profile)
    base = re.sub(r"[^a-z0-9]+", "-", label_for(text, "cv").lower()).strip("-")
    return base[:48] or "cv"


def save(*, profile: Profile, text: str, filename: str, label: str) -> Resume:
    """Add a CV, or replace the one with the same profile and slug."""
    slug = slug_for(profile, text)
    with session_scope() as session:
        resume = session.scalar(
            select(Resume).where(Resume.profile == str(profile), Resume.slug == slug)
        )
        if resume is None:
            resume = Resume(
                id=uuid.uuid4().hex[:16],
                profile=str(profile),
                slug=slug,
                label=label,
                filename=filename[:200],
                text=text,
            )
            session.add(resume)
        else:
            resume.label = label
            resume.filename = filename[:200]
            resume.text = text
            resume.updated_at = datetime.now(UTC)
        session.flush()
        session.expunge(resume)
        log.info("cv saved", extra={"profile": str(profile), "resume_id": resume.id})
        return resume


def replace_chunks(resume_id: str, rows: list[ChunkRow]) -> int:
    """Swap a CV's passages for `rows`. Returns how many were stored."""
    with session_scope() as session:
        resume = session.scalar(
            select(Resume).options(selectinload(Resume.chunks)).where(Resume.id == resume_id)
        )
        if resume is None:
            return 0
        resume.chunks.clear()
        session.flush()
        for index, text, section, vector, model in rows:
            resume.chunks.append(
                ResumeChunk(
                    chunk_index=index,
                    text=text,
                    section=section,
                    embedding=vector,
                    embedding_model=model,
                )
            )
        return len(rows)


def get(resume_id: str) -> Resume | None:
    with session_scope() as session:
        resume = session.get(Resume, resume_id)
        if resume is not None:
            session.expunge(resume)
        return resume


def list_resumes() -> list[Resume]:
    """Every CV of the current account, newest first."""
    with session_scope() as session:
        rows = list(session.scalars(select(Resume).order_by(Resume.updated_at.desc())))
        for row in rows:
            session.expunge(row)
        return rows


def latest_for(profile: Profile) -> Resume | None:
    """The CV a profile's tools read: the only one, or the newest on the shelf."""
    with session_scope() as session:
        resume = session.scalar(
            select(Resume)
            .where(Resume.profile == str(profile))
            .order_by(Resume.updated_at.desc())
            .limit(1)
        )
        if resume is not None:
            session.expunge(resume)
        return resume


def delete(resume_id: str) -> bool:
    """Remove a CV and its passages. Returns whether there was one."""
    with session_scope() as session:
        resume = session.get(Resume, resume_id)
        if resume is None:
            return False
        session.delete(resume)
        return True


def all_chunks() -> list[tuple[ResumeChunk, Resume]]:
    """Every passage of the current account's CVs, with the CV it came from."""
    with session_scope() as session:
        statement = (
            select(ResumeChunk, Resume)
            .join(Resume, ResumeChunk.resume_id == Resume.id)
            .order_by(Resume.id, ResumeChunk.chunk_index)
        )
        rows = [(row[0], row[1]) for row in session.execute(statement).all()]
        # One CV appears once per passage; detaching everything at once avoids
        # detaching the same CV twice.
        session.expunge_all()
        return rows
