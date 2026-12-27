"""Turning postings into rows.

The only place that bridges a source and the database. Everything arriving here
is already normalised, so this is deliberately dull: upsert each posting, count
what happened, report it.

Counting new against updated is done by comparing row counts around the write
rather than by asking `upsert_job` to report. That keeps the repository's
signature honest - it performs an upsert, and an upsert does not naturally know
whether you consider the result new.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from career_copilot.core.logging import get_logger
from career_copilot.core.types import Profile
from career_copilot.jobs.base import JobPosting, JobSource
from career_copilot.storage import jobs as repo
from career_copilot.storage.db import init_db

__all__ = [
    "SyncReport",
    "fetch_kwargs_for",
    "save_posting",
    "sync_for_account",
    "sync_role_titles",
    "sync_source",
]

log = get_logger(__name__)


@dataclass(frozen=True)
class SyncReport:
    source: str
    fetched: int
    added: int
    updated: int
    unclassified: int

    def summary(self) -> str:
        return (
            f"{self.source}: {self.fetched} fetched, {self.added} new, "
            f"{self.updated} already known, {self.unclassified} without a profile"
        )


def save_posting(posting: JobPosting) -> str:
    """Store one posting and return its id. Idempotent by fingerprint."""
    init_db()
    job = repo.upsert_job(
        source=posting.source,
        title=posting.title,
        company=posting.company,
        description=posting.description,
        location=posting.location,
        url=posting.url,
        posted_at=posting.posted_at,
        profile=posting.profile,
        language=posting.language,
    )
    return job.id


def fetch_kwargs_for(source: JobSource, **requested: object) -> dict[str, object]:
    """Keep only the filters this source actually takes.

    The sources do not share every filter - `remote_only` means something to
    Arbeitnow and nothing to the others - and a caller that sends the union of
    them all gets a `TypeError`, which is not a `CopilotError` and so escapes
    the per-source error handling and fails the whole request.

    Reading the signature rather than keeping a table of source names means a
    new source cannot reintroduce that bug by being added in one place and
    forgotten in another.
    """
    parameters = inspect.signature(source.fetch).parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return dict(requested)
    return {name: value for name, value in requested.items() if name in parameters}


def sync_source(source: JobSource, **fetch_kwargs: object) -> SyncReport:
    """Fetch from a source and write everything it returns.

    Raises:
        JobSourceError: the source failed. Nothing is written in that case,
            because the fetch completes before the first write.
    """
    init_db()
    postings = source.fetch(**cast(Any, fetch_kwargs))
    return _save_all(source.name, postings)


def sync_role_titles(source: JobSource, titles: Sequence[str], *, limit: int) -> SyncReport:
    """Fetch postings for roles outside the expert packs, in the person's own words.

    The packs carry their own search vocabulary; a role like "Nurse" or
    "Marketing Manager" has none, and before this a person aiming for one was
    sent the packs' tech postings - the role they typed was never searched for.
    Each title is now a search of its own (a board that takes one search term
    would otherwise get "Nurse Marketing Manager"), with no category filter.

    A posting the classifier cannot place in a pack is labelled General, the
    track these roles belong to, so it shows on the Jobs page and reaches the
    daily agent instead of being filed as "matches none of your tracks".

    Raises:
        JobSourceError: the source failed. Nothing is written in that case.
    """
    init_db()
    collected: list[JobPosting] = []
    seen: set[tuple[str, str, str | None]] = set()
    for title in titles:
        kwargs = fetch_kwargs_for(
            source,
            limit=limit,
            keywords=(title,),
            category=None,
            location=None,
            remote_only=False,
        )
        for posting in source.fetch(**cast(Any, kwargs)):
            key = (posting.title, posting.company, posting.location)
            if key in seen:
                continue
            seen.add(key)
            collected.append(
                posting if posting.profile else replace(posting, profile=Profile.GENERAL)
            )
    return _save_all(source.name, collected)


def sync_for_account(
    source: JobSource,
    *,
    tracks: Sequence[Profile],
    general_titles: Sequence[str],
    limit: int,
    keywords: Sequence[str] = (),
    location: str | None = None,
    remote_only: bool = False,
) -> SyncReport:
    """One account's fetch from one board: its packs, and its other roles.

    - Words typed for this fetch win, as before: one search with them.
    - Otherwise the packs' own vocabulary for the account's pack tracks, and
      a search per role title for its roles outside every pack.
    - An account with only roles outside the packs gets only those searches. It
      used to get every pack's search, because "no tracks" meant "all tracks".
    """
    pack_tracks = tuple(track for track in tracks if track is not Profile.GENERAL)
    if keywords or pack_tracks or not general_titles:
        report = sync_source(
            source,
            **fetch_kwargs_for(
                source,
                limit=limit,
                keywords=tuple(keywords),
                location=location,
                remote_only=remote_only,
                profiles=pack_tracks,
            ),
        )
        if keywords or not general_titles:
            return report
    else:
        report = SyncReport(source=source.name, fetched=0, added=0, updated=0, unclassified=0)
    extra = sync_role_titles(source, general_titles, limit=limit)
    return SyncReport(
        source=source.name,
        fetched=report.fetched + extra.fetched,
        added=report.added + extra.added,
        updated=report.updated + extra.updated,
        unclassified=report.unclassified + extra.unclassified,
    )


def _save_all(source_name: str, postings: Sequence[JobPosting]) -> SyncReport:
    """Write the postings and count what was new."""
    before = repo.count_jobs()
    for posting in postings:
        save_posting(posting)
    added = repo.count_jobs() - before

    report = SyncReport(
        source=source_name,
        fetched=len(postings),
        added=added,
        updated=len(postings) - added,
        unclassified=sum(1 for posting in postings if posting.profile is None),
    )
    log.info("sync complete", extra={"source": source_name, "added": added})
    return report
