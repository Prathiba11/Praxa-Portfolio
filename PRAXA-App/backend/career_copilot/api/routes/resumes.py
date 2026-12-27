"""Your own CVs, uploaded from the browser and kept in your account.

A CV arrives as Markdown or text, or as a Word or PDF file (sent as base64,
which keeps the API to JSON and needs no multipart dependency). The text is
read out of it (`documents.extract`), stored as the account's CV for that
profile, and split into searchable passages with their vectors
(`rag.personal`). From then on every part of the system that reads a CV -
retrieval, fit scoring, tailoring, cover letters, interview practice - reads
this one, and only for this account.

**One CV per tracked profile, a shelf for General.** Uploading to DevOps
replaces the DevOps CV; uploading to General adds to the shelf, unless a CV
with the same heading is already there, which it replaces. The tools use the
newest CV on the shelf, and the list says which one that is.

**Nothing on disk.** CVs used to be files in `data/kb/resumes/`, indexed into
the one shared search index - which on a server would have put every user's
CV in every other user's answers. Rows owned by the account, filtered by the
session and by row-level security on Supabase, are what keeps them apart.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import Field

from career_copilot.api.schemas import Camel, ProfileValue, profile_value
from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError
from career_copilot.core.logging import get_logger
from career_copilot.core.packs import PACKS
from career_copilot.core.types import Profile
from career_copilot.documents.extract import ExtractionError, extract_cv_text
from career_copilot.rag.personal import index_resume
from career_copilot.storage import resumes as resumes_repo
from career_copilot.storage import roles as roles_repo
from career_copilot.storage.db import init_db
from career_copilot.storage.models import Resume

__all__ = ["router"]

log = get_logger(__name__)

router = APIRouter(tags=["resumes"], prefix="/resumes")

#: A CV is a document, not a corpus. Two hundred thousand characters of "CV"
#: is either a mistake or something that is not a CV.
_MAX_CHARS = 200_000
_MIN_CHARS = 200


class ResumeUpload(Camel):
    profile: ProfileValue
    #: What the browser called the file. Decides how it is read (.pdf, .docx,
    #: .md, .txt) and is shown in the list - never used as a path.
    filename: str = Field(default="", max_length=200)
    #: The text, for Markdown and plain-text files the browser read itself.
    content: str | None = Field(default=None, max_length=_MAX_CHARS)
    #: The file itself, base64, for Word and PDF.
    content_base64: str | None = Field(default=None, max_length=16_000_000)


class ResumeOut(Camel):
    profile: ProfileValue
    #: Identifies one row. For a tracked profile it is the profile name, because
    #: there is exactly one CV. On the General shelf it is the file's stem, so
    #: several rows can share a profile and still be addressed individually.
    id: str
    #: What to show. Taken from the document's first heading where there is one,
    #: because "General" on four rows tells the reader nothing.
    label: str
    #: False means the sample CV is standing in - a fictional person, which the
    #: user needs to know before they trust an answer about "their" experience.
    is_yours: bool
    characters: int
    updated_at: datetime | None
    #: True for the General CV that `load_resume` would pick right now. Exactly
    #: one row can carry it, and the interface says so rather than leaving the
    #: user to guess which of several is in use.
    in_use: bool = False


class IndexResult(Camel):
    profile: ProfileValue
    documents: int
    chunks: int
    message: str


#: Shown when a tracked profile has no CV yet and so has no heading to read a
#: name from. The General shelf never needs one - an empty shelf has no rows.
PROFILE_LABELS: dict[Profile, str] = {item.profile: item.label for item in PACKS}


def _row(resume: Resume, *, in_use: bool = False) -> ResumeOut:
    profile = Profile(resume.profile)
    return ResumeOut(
        profile=profile_value(profile),
        id=str(profile) if profile is not Profile.GENERAL else resume.id,
        label=resume.label,
        is_yours=True,
        characters=len(resume.text),
        updated_at=resume.updated_at,
        in_use=in_use,
    )


@router.get("", response_model=list[ResumeOut])
def list_resumes() -> list[ResumeOut]:
    """One row per track, then every CV on the General shelf, newest first.

    The tracks are the packs of the user's target roles and of the CVs they
    already hold (`storage.roles.tracks`) - not every pack there is.

    A tracked profile with no CV yet still gets a row, marked as not yours, so
    the page can offer the upload. The newest General CV carries `in_use`:
    it is the one a General tailoring reads.
    """
    init_db()
    stored = resumes_repo.list_resumes()
    by_profile = {row.profile: row for row in reversed(stored)}
    out: list[ResumeOut] = []
    for profile in roles_repo.tracks():
        if profile is Profile.GENERAL:
            continue
        resume = by_profile.get(str(profile))
        if resume is not None:
            out.append(_row(resume))
        else:
            out.append(
                ResumeOut(
                    profile=profile_value(profile),
                    id=str(profile),
                    label=PROFILE_LABELS[profile],
                    is_yours=False,
                    characters=0,
                    updated_at=None,
                )
            )
    shelf = [row for row in stored if row.profile == str(Profile.GENERAL)]
    out.extend(_row(resume, in_use=index == 0) for index, resume in enumerate(shelf))
    return out


def _text_of(payload: ResumeUpload) -> str:
    """The upload's text, from whichever form it arrived in."""
    if payload.content_base64:
        try:
            raw = base64.b64decode(payload.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="The file did not arrive intact.") from exc
        if len(raw) > get_settings().max_upload_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail="That file is too large for a CV.")
        name = payload.filename or "cv.pdf"
    elif payload.content is not None:
        raw = payload.content.encode("utf-8")
        name = payload.filename if payload.filename.lower().endswith((".md", ".txt")) else "cv.md"
    else:
        raise HTTPException(status_code=400, detail="No file was sent.")

    try:
        text = extract_cv_text(name, raw)
    except ExtractionError as exc:
        raise HTTPException(status_code=400, detail=f"{exc.user_message} ({exc.detail})") from exc
    if len(text) > _MAX_CHARS:
        raise HTTPException(status_code=413, detail="That is far longer than a CV.")
    return text


@router.post("", response_model=IndexResult, status_code=201)
def upload_resume(payload: ResumeUpload) -> IndexResult:
    """Add or replace a CV, and make it searchable."""
    init_db()
    text = _text_of(payload)
    profile = Profile(payload.profile)
    label = resumes_repo.label_for(text, PROFILE_LABELS[profile])
    slug = resumes_repo.slug_for(profile, text)
    previous = next(
        (
            row
            for row in resumes_repo.list_resumes()
            if row.profile == str(profile) and row.slug == slug
        ),
        None,
    )

    resume = resumes_repo.save(profile=profile, text=text, filename=payload.filename, label=label)
    try:
        chunks = index_resume(resume)
    except CopilotError as exc:
        # Put back whatever was there: a CV nothing can search would answer
        # every question with "no evidence", and look fine doing it.
        if previous is None:
            resumes_repo.delete(resume.id)
        else:
            restored = resumes_repo.save(
                profile=profile,
                text=previous.text,
                filename=previous.filename,
                label=previous.label,
            )
            index_resume(restored)
        log.warning("resume upload failed to index", extra={"detail": exc.detail})
        raise HTTPException(status_code=500, detail=exc.user_message) from exc

    log.info(
        "resume saved and indexed",
        extra={"profile": payload.profile, "chunks": chunks, "characters": len(text)},
    )
    return IndexResult(
        profile=payload.profile,
        documents=1,
        chunks=chunks,
        message=f"Saved. {chunks} passages from this CV are now searchable.",
    )


@router.delete("/general/{resume_id}", response_model=IndexResult)
def remove_general_resume(resume_id: str) -> IndexResult:
    """Remove one CV from the General shelf.

    Declared before `/{profile}`: FastAPI matches in order, and `general` would
    otherwise be caught by the profile route.
    """
    init_db()
    resume = resumes_repo.get(resume_id)
    if resume is None or resume.profile != str(Profile.GENERAL):
        raise HTTPException(status_code=404, detail="There is no CV on the shelf with that name.")
    resumes_repo.delete(resume_id)
    log.info("general CV removed", extra={"id": resume_id})
    return IndexResult(profile="general", documents=0, chunks=0, message="Removed.")


@router.delete("/{profile}", response_model=IndexResult)
def remove_resume(profile: ProfileValue) -> IndexResult:
    """Take your CV for a tracked profile back out."""
    init_db()
    resume = resumes_repo.latest_for(Profile(profile))
    if resume is None or profile == str(Profile.GENERAL):
        raise HTTPException(status_code=404, detail="There is no CV stored for that profile.")
    resumes_repo.delete(resume.id)
    log.info("resume removed", extra={"profile": profile})
    return IndexResult(profile=profile, documents=0, chunks=0, message="Removed.")
