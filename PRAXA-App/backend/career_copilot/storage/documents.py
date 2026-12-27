"""Repository for approved documents - the tailored CVs and letters a user kept."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from career_copilot.core.logging import get_logger
from career_copilot.storage.db import session_scope
from career_copilot.storage.models import SavedDocument
from career_copilot.storage.tracker import track_in

__all__ = ["delete", "get", "list_documents", "save"]

log = get_logger(__name__)


def save(
    *,
    kind: str,
    profile: str,
    language: str,
    job_id: str | None,
    job_label: str,
    stem: str,
    body: str,
) -> SavedDocument:
    """Keep an approved document. Every approval is its own row.

    A document made for a saved posting also puts that posting on the
    application tracker, so the CV you sent is next to the row you track.
    """
    with session_scope() as session:
        document = SavedDocument(
            id=uuid.uuid4().hex[:16],
            kind=kind,
            profile=profile,
            language=language,
            job_id=job_id,
            job_label=job_label[:400],
            stem=stem[:200],
            body=body,
        )
        session.add(document)
        if job_id is not None:
            track_in(session, job_id)
        session.flush()
        session.expunge(document)
        log.info("document saved", extra={"document_id": document.id, "kind": kind})
        return document


def get(document_id: str) -> SavedDocument | None:
    with session_scope() as session:
        document = session.get(SavedDocument, document_id)
        if document is not None:
            session.expunge(document)
        return document


def list_documents(limit: int = 100) -> list[SavedDocument]:
    """The current account's documents, newest first."""
    with session_scope() as session:
        rows = list(
            session.scalars(
                select(SavedDocument).order_by(SavedDocument.created_at.desc()).limit(limit)
            )
        )
        session.expunge_all()
        return rows


def delete(document_id: str) -> bool:
    with session_scope() as session:
        document = session.get(SavedDocument, document_id)
        if document is None:
            return False
        session.delete(document)
        return True
