"""Copy what the local database holds into one Supabase account.

    python scripts/import_local_data.py --email you@example.com
    python scripts/import_local_data.py --email you@example.com --dry-run

Before accounts existed, PRAXA kept everything in one SQLite file on this
machine: saved jobs and their application status, interview history, what it
remembers, and answer ratings. Once SUPABASE_DB_URL is set the server uses
Supabase instead, which starts empty. This copies the file's rows into the
account registered with `--email` - register and confirm it in the app first.

**Safe to run again.** A job, interview or rating already in the account is
skipped, not duplicated; a fact already remembered is left as it is. The
local file is only read, never changed or deleted.

Job ids change on the way: in Supabase an id is unique per account
(`storage.owner.owned_id`), and the copied applications and interviews are
pointed at the new ids.

**CVs too.** The CV files in `data/kb/resumes/` (one per profile, and the
General shelf) become the account's CVs and are made searchable - which loads
the embedding model, so the first run takes a minute. Sample CVs are never
copied. Approved documents in `data/output/` are not copied; generate them
again from the account.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, select

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError, CopilotError
from career_copilot.core.logging import configure_logging
from career_copilot.core.types import Profile
from career_copilot.storage.accounts import owner_for_email
from career_copilot.storage.db import init_db, session_scope
from career_copilot.storage.models import (
    Application,
    Base,
    InterviewAnswer,
    InterviewSession,
    Job,
    MemoryFact,
    ResponseFeedback,
    UtcDateTime,
)
from career_copilot.storage.owner import acting_as, owned_id


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Copy the local database into an account.")
    parser.add_argument("--email", required=True, help="the account to copy into")
    parser.add_argument(
        "--from",
        dest="source",
        type=Path,
        default=None,
        help="the SQLite file (default: CC_DB_PATH)",
    )
    parser.add_argument("--dry-run", action="store_true", help="count what would be copied")
    return parser.parse_args(argv)


def _read(path: Path, table: str) -> list[dict[str, Any]]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
        if not exists:
            return []
        return [dict(row) for row in connection.execute(f"SELECT * FROM {table}")]
    finally:
        connection.close()


def _parse_time(value: object) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _values(model: type[Base], row: dict[str, Any], *, skip: set[str]) -> dict[str, Any]:
    """The row's values for `model`'s columns, converted from SQLite's types."""
    values: dict[str, Any] = {}
    for column in model.__table__.columns:
        name = column.name
        if name in skip or name == "owner_id" or name not in row:
            continue
        value = row[name]
        if isinstance(column.type, UtcDateTime):
            value = _parse_time(value)
        elif isinstance(column.type, Boolean) and value is not None:
            value = bool(value)
        values[name] = value
    return values


def import_rows(path: Path) -> dict[str, int]:
    """Copy every table into the current owner's account. Returns what was added."""
    added = dict.fromkeys(("jobs", "applications", "interviews", "answers", "facts", "ratings"), 0)
    jobs = _read(path, "jobs")
    by_job = {row["job_id"]: row for row in _read(path, "applications")}
    answers: dict[str, list[dict[str, Any]]] = {}
    for row in _read(path, "interview_answers"):
        answers.setdefault(row["session_id"], []).append(row)

    with session_scope() as session:
        new_ids: dict[str, str] = {}
        for row in jobs:
            new_id = owned_id(row["id"])
            new_ids[row["id"]] = new_id
            if session.get(Job, new_id) is not None:
                continue
            session.add(Job(id=new_id, **_values(Job, row, skip={"id"})))
            added["jobs"] += 1
            application = by_job.get(row["id"])
            if application is not None:
                session.add(
                    Application(
                        job_id=new_id, **_values(Application, application, skip={"id", "job_id"})
                    )
                )
                added["applications"] += 1
        session.flush()

        for row in _read(path, "interview_sessions"):
            if session.get(InterviewSession, row["id"]) is not None:
                continue
            values = _values(InterviewSession, row, skip={"job_id"})
            session.add(InterviewSession(job_id=new_ids.get(row.get("job_id") or ""), **values))
            added["interviews"] += 1
            for answer in answers.get(row["id"], []):
                session.add(InterviewAnswer(**_values(InterviewAnswer, answer, skip={"id"})))
                added["answers"] += 1
        session.flush()

        known_facts = set(session.scalars(select(MemoryFact.fingerprint)))
        for row in _read(path, "memory_facts"):
            if row["fingerprint"] in known_facts:
                continue
            session.add(MemoryFact(**_values(MemoryFact, row, skip={"id"})))
            known_facts.add(row["fingerprint"])
            added["facts"] += 1

        known_ratings = set(session.scalars(select(ResponseFeedback.message_id)))
        for row in _read(path, "response_feedback"):
            if row["message_id"] in known_ratings:
                continue
            session.add(ResponseFeedback(**_values(ResponseFeedback, row, skip={"id"})))
            known_ratings.add(row["message_id"])
            added["ratings"] += 1
    return added


def import_cvs(resume_dir: Path) -> int:
    """Copy CV files into the current account and index them. Returns how many."""
    from career_copilot.rag.personal import index_resume
    from career_copilot.storage import resumes as resumes_repo

    files = [
        (Profile(path.stem), path)
        for path in sorted(resume_dir.glob("*.md"))
        if _is_profile(path.stem)
    ]
    files += [(Profile.GENERAL, path) for path in sorted((resume_dir / "general").glob("*.md"))]
    copied = 0
    for profile, path in files:
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            continue
        label = resumes_repo.label_for(text, path.stem)
        resume = resumes_repo.save(profile=profile, text=text, filename=path.name, label=label)
        index_resume(resume)
        copied += 1
    return copied


def _is_profile(name: str) -> bool:
    return name in {str(profile) for profile in Profile if profile is not Profile.GENERAL}


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    configure_logging(level="WARNING")
    try:
        settings = get_settings()
        source = args.source or settings.db_path
        if not source.exists():
            raise ConfigError(f"there is no local database at {source}")
        if settings.storage_backend != "supabase":
            raise ConfigError("SUPABASE_DB_URL is not set - there is nowhere to copy to")
        if args.dry_run:
            for table in ("jobs", "applications", "interview_sessions", "memory_facts"):
                print(f"  {table:<20} {len(_read(source, table))} row(s) in {source.name}")
            return 0
        init_db()
        owner = owner_for_email(args.email)
        with acting_as(owner):
            added = import_rows(source)
            added["cvs"] = import_cvs(settings.data_dir / "kb" / "resumes")
    except CopilotError as exc:
        print(f"FAILED: {exc.user_message}\n  {exc.detail}", file=sys.stderr)
        return 1

    print(f"Copied into {args.email}:")
    for name, count in added.items():
        print(f"  {name:<13} {count}")
    print("Jobs, interviews, facts and ratings already in the account were left as they were;")
    print("each CV replaced the account's CV for the same profile, if it had one.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
