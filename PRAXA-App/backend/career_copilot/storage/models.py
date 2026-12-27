"""SQLAlchemy models.

Job postings are RECORDS, not prose. They have a company, a location, a date and
a status, and the questions asked of them - "what is new today", "which have I
applied to", "how often does Terraform appear" - are counting and filtering
questions. Those belong in SQL, where the answer is exact.

The semantic half (find me roles *like* this one) stays in the vector store. The
two are deliberately separate; conflating them is the most common design error
in this kind of application.

Interview practice lands here for the same reason. "Which dimension am I weakest
at, across every session, in the DevOps profile?" is an averaging question over
records, and the Progress dashboard is built entirely out of questions like it.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from sqlalchemy import (
    DateTime,
    Dialect,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from career_copilot.core.types import ApplicationStatus

__all__ = [
    "AgentRun",
    "AgentSetting",
    "Application",
    "Base",
    "DecisionPriorities",
    "InterviewAnswer",
    "InterviewSession",
    "Job",
    "JobFacts",
    "MemoryFact",
    "OperatorLimits",
    "Owned",
    "ResponseFeedback",
    "Resume",
    "ResumeChunk",
    "SavedDocument",
    "StudyPack",
    "TargetRole",
    "TrackerEntry",
    "UsageDay",
    "UtcDateTime",
    "fact_fingerprint",
    "job_fingerprint",
]

_NOISE = re.compile(
    r"\b(gmbh|ag|se|kg|ltd|limited|inc|bv|nv|sarl|m/w/d|w/m/d|d/m/w|senior|sr|junior|jr)\b",
    re.IGNORECASE,
)
_NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)


def job_fingerprint(company: str, title: str, location: str | None) -> str:
    """Stable id for deduplication across sources.

    The same role appears on several boards with cosmetic differences -
    "Senior DevOps Engineer / Bosch" versus "DevOps Engineer (m/w/d) /
    Robert Bosch GmbH". Normalising away the noise before hashing collapses them.
    """
    parts = [company or "", title or "", location or ""]
    normalised = " ".join(parts).lower()
    normalised = _NOISE.sub(" ", normalised)
    normalised = _NON_WORD.sub(" ", normalised)
    normalised = " ".join(normalised.split())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:16]


def fact_fingerprint(text: str) -> str:
    """Stable id for one remembered fact, so the same one is never stored twice.

    Normalised the same way a job is: case, punctuation and spacing carry no
    meaning here. "Wants to stay in Stuttgart" and "wants to stay in Stuttgart."
    are one fact, and a model asked the same question on two days will phrase it
    both ways.
    """
    normalised = _NON_WORD.sub(" ", text.lower())
    normalised = " ".join(normalised.split())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:16]


def _now() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """Timezone-aware datetimes, even on SQLite.

    SQLite has no datetime type - it stores a string and throws the offset away,
    so a value written as aware comes back naive and comparing the two raises.
    Normalising to UTC on write and re-attaching it on read means every datetime
    that leaves the storage layer is aware, whatever the backend underneath.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class Owned:
    """A row that belongs to one account.

    Every table below mixes this in, and `storage.db` relies on the mixin: it
    adds `owner_id = <current owner>` to every query against an `Owned` table,
    and stamps the current owner on every new row, refusing a row stamped with
    anyone else. On Supabase the database checks the same column a second time,
    with row-level security (`storage.postgres`), so a query that somehow got
    past the first check still returns nothing that is not yours.

    A plain string, not a foreign key to Supabase's user table: the local
    database has no such table, and the id is Supabase's user id (a UUID) or
    `LOCAL_OWNER`.
    """

    owner_id: Mapped[str] = mapped_column(String(64), index=True)


class Job(Owned, Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str] = mapped_column(String(200))
    location: Mapped[str | None] = mapped_column(String(200), default=None)
    url: Mapped[str | None] = mapped_column(String(1000), default=None)
    description: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(8), default=None)

    profile: Mapped[str | None] = mapped_column(String(40), default=None)
    fit_score: Mapped[float | None] = mapped_column(default=None)

    posted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    application: Mapped[Application | None] = relationship(
        back_populates="job", uselist=False, cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_jobs_profile_seen", "profile", "first_seen_at"),
        Index("ix_jobs_company", "company"),
    )


class Application(Owned, Base):
    """One row per job you have engaged with. Absence means "not yet triaged"."""

    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    status: Mapped[str] = mapped_column(String(20), default=ApplicationStatus.INTERESTED)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    cv_path: Mapped[str | None] = mapped_column(String(500), default=None)
    letter_path: Mapped[str | None] = mapped_column(String(500), default=None)

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now, onupdate=_now)

    job: Mapped[Job] = relationship(back_populates="application")

    __table_args__ = (Index("ix_applications_status", "status"),)


class TrackerEntry(Owned, Base):
    """The tracker's columns for one application: dates and the next step.

    Beside `Application` rather than in it, on purpose. Supabase already holds
    an `applications` table, and `storage.postgres.prepare` creates tables but
    never alters one - a change of shape would be a migration. A new table
    needs none: it is created on the next start, on SQLite and on Supabase
    alike, with row-level security like every other owned table.

    Dates are ISO strings ("2026-10-07"), as `UsageDay.day` is: a day, not a
    moment, so there is no time zone to get wrong.
    """

    __tablename__ = "tracker_entries"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    applied_on: Mapped[str | None] = mapped_column(String(10), default=None)
    next_step: Mapped[str | None] = mapped_column(String(300), default=None)
    follow_up_on: Mapped[str | None] = mapped_column(String(10), default=None)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now, onupdate=_now)

    __table_args__ = (UniqueConstraint("owner_id", "job_id", name="uq_tracker_owner_job"),)


class JobFacts(Owned, Base):
    """What one posting says about language, place, pay and level.

    Read out of the posting by a model once (`tools.posting_facts`) and kept,
    so the "Should I apply?" decision can be recomputed for free whenever the
    person changes what matters to them. "unknown" is a real value: the
    posting did not say, and the decision treats it as not known rather than
    as good or bad.
    """

    __tablename__ = "job_facts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    german: Mapped[str] = mapped_column(String(10), default="unknown")
    work_mode: Mapped[str] = mapped_column(String(10), default="unknown")
    city: Mapped[str | None] = mapped_column(String(120), default=None)
    salary_min_eur: Mapped[int | None] = mapped_column(default=None)
    salary_max_eur: Mapped[int | None] = mapped_column(default=None)
    seniority: Mapped[str] = mapped_column(String(10), default="unknown")
    model: Mapped[str] = mapped_column(String(120), default="")
    extracted_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    __table_args__ = (UniqueConstraint("owner_id", "job_id", name="uq_job_facts_owner_job"),)


class DecisionPriorities(Owned, Base):
    """What matters to one person when deciding whether to apply.

    One row per account; no row means the defaults (`core.decision`). Weights
    run 0 (ignore) to 3 (high). `musts` names the criteria that are
    deal-breakers: one of them failing outright means Skip, whatever the rest
    say. Lists are stored comma-separated - they are short, closed sets.
    """

    __tablename__ = "decision_priorities"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    weight_fit: Mapped[int] = mapped_column(default=3)
    weight_language: Mapped[int] = mapped_column(default=2)
    weight_location: Mapped[int] = mapped_column(default=2)
    weight_salary: Mapped[int] = mapped_column(default=1)
    weight_seniority: Mapped[int] = mapped_column(default=1)
    musts: Mapped[str] = mapped_column(String(100), default="")
    german_level: Mapped[str] = mapped_column(String(10), default="basic")
    locations: Mapped[str] = mapped_column(String(300), default="")
    work_modes: Mapped[str] = mapped_column(String(40), default="remote,hybrid,onsite")
    min_salary_eur: Mapped[int | None] = mapped_column(default=None)
    seniorities: Mapped[str] = mapped_column(String(60), default="")
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now, onupdate=_now)

    __table_args__ = (UniqueConstraint("owner_id", name="uq_decision_priorities_owner"),)


class StudyPack(Owned, Base):
    """What to read before an interview for one posting, and a quiz on it.

    Built from the shared library only (`tools/study.py`): a model picks the
    topics the posting asks for, the library is searched for them, and a model
    writes a short quiz *from the passages found* - every question names the
    passage it came from. The answers stay on the server; the quiz is graded
    there, so the page never holds them before you answer.

    JSON columns, as `AgentRun` has: the page shows a pack as it was made, it
    is never queried into. One pack per posting; building again replaces it.
    """

    __tablename__ = "study_packs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    topics: Mapped[str] = mapped_column(Text, default="[]")
    reading: Mapped[str] = mapped_column(Text, default="[]")
    quiz: Mapped[str] = mapped_column(Text, default="[]")
    #: Best quiz result so far, and how many times it was taken.
    best_score: Mapped[int | None] = mapped_column(default=None)
    attempts: Mapped[int] = mapped_column(default=0)
    model: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    __table_args__ = (UniqueConstraint("owner_id", "job_id", name="uq_study_owner_job"),)


class InterviewSession(Owned, Base):
    """One sitting: a profile, a persona, and the answers that came out of it."""

    __tablename__ = "interview_sessions"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    profile: Mapped[str] = mapped_column(String(40))
    persona: Mapped[str] = mapped_column(String(40))
    difficulty: Mapped[str] = mapped_column(String(20))

    # Stored rather than re-read from the sidebar, so a session resumed after a
    # browser refresh is the same session it was: five questions asked of a
    # skeptical principal, not however the controls happen to be set now.
    planned_questions: Mapped[int] = mapped_column(default=5)

    # Practising for a specific posting is the useful case, but the session has
    # to outlive the posting - a job you no longer track should not delete the
    # record of how you performed against it. Hence SET NULL, not CASCADE.
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )

    started_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    summary: Mapped[str | None] = mapped_column(Text, default=None)

    answers: Mapped[list[InterviewAnswer]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="InterviewAnswer.position",
    )

    __table_args__ = (Index("ix_sessions_profile_started", "profile", "started_at"),)


class InterviewAnswer(Owned, Base):
    """One question, one answer, five scores.

    The rubric dimensions are columns rather than a JSON blob or a child table.
    They are a fixed domain constant - the rubric IS these five things - and
    every question the Progress page asks is an average or a trend over one of
    them. `AVG(specificity) GROUP BY profile` is the whole feature; against JSON
    it would be a table scan in Python, and against a child table it would be a
    join for no gain. The cost is that changing the rubric is a migration, which
    is the correct amount of friction for changing what a score means.
    """

    __tablename__ = "interview_answers"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("interview_sessions.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column()

    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    is_probe: Mapped[bool] = mapped_column(default=False)

    # "typed" or "voice". Worth knowing: a spoken answer and a written one are
    # not the same performance, and comparing them without the label misleads.
    captured_as: Mapped[str] = mapped_column(String(10), default="typed")
    word_count: Mapped[int] = mapped_column(default=0)
    duration_seconds: Mapped[float | None] = mapped_column(default=None)

    structure: Mapped[float] = mapped_column(default=0.0)
    specificity: Mapped[float] = mapped_column(default=0.0)
    ownership: Mapped[float] = mapped_column(default=0.0)
    impact: Mapped[float] = mapped_column(default=0.0)
    relevance: Mapped[float] = mapped_column(default=0.0)

    feedback: Mapped[str | None] = mapped_column(Text, default=None)
    improved_answer: Mapped[str | None] = mapped_column(Text, default=None)
    answered_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    session: Mapped[InterviewSession] = relationship(back_populates="answers")

    __table_args__ = (Index("ix_answers_session_position", "session_id", "position"),)


class MemoryFact(Owned, Base):
    """Something durable the user said about their own search.

    Deliberately narrow. This is not a transcript and not a summary of the
    conversation - it is the handful of standing facts that change how the next
    answer should be written: what they are looking for, where, in what
    language, and what they will not accept.

    **Every row is deletable and every row says where it came from.** `origin`
    separates what the user stated outright from what the extractor inferred
    from a turn, because a user reviewing this page needs to know which of these
    they actually said. That distinction is also what makes deletion meaningful:
    it is their data, about their job search, and they get to correct it.

    `fingerprint` is unique per account, which is what stops the extractor re-storing the
    same fact on every turn that mentions it.
    """

    __tablename__ = "memory_facts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(String(16))

    category: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(String(300))
    origin: Mapped[str] = mapped_column(String(10), default="extracted")

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)
    # Bumped whenever a turn restates the fact. Recency is what decides which
    # facts survive the cap, so a preference mentioned once in April should not
    # outrank one repeated all week.
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    __table_args__ = (
        Index("ix_memory_category_seen", "category", "last_seen_at"),
        # Unique per account: two people can hold the same preference.
        UniqueConstraint("owner_id", "fingerprint", name="uq_memory_owner_fingerprint"),
    )


class ResponseFeedback(Owned, Base):
    """One rating the user gave one answer.

    Only rated turns are stored, and that is the whole design. The application
    keeps no transcript - `docs/memory.md` says so and means it - so a table
    that recorded every exchange in order to make ratings joinable would quietly
    turn this into the thing that page promises it is not. Storing the question
    and the answer *on the rating* keeps the row self-contained: a thumbs-down
    is readable months later without a transcript existing for the turns nobody
    rated.

    Both texts are masked before they arrive here, like everything else that
    reaches the store.

    `message_id` is unique (per account) because a rating is a current opinion, not a log.
    Changing your mind replaces the row rather than appending a second one, so
    the tally is always a count of answers rather than a count of clicks.
    """

    __tablename__ = "response_feedback"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(32))
    thread_id: Mapped[str] = mapped_column(String(64))

    rating: Mapped[str] = mapped_column(String(8))
    mode: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(120))

    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    __table_args__ = (
        Index("ix_feedback_rating_created", "rating", "created_at"),
        UniqueConstraint("owner_id", "message_id", name="uq_feedback_owner_message"),
    )


class Resume(Owned, Base):
    """One CV, as its owner uploaded it.

    The text is kept whole - tailoring and fit scoring read the complete
    document, never retrieved fragments - and its chunks are stored beside it
    for search (`ResumeChunk`). Both belong to one account, like every other
    row, so a CV is filtered and protected by row-level security exactly as a
    saved job is.

    A tracked profile holds one CV; `general` is a shelf of several, told
    apart by `slug` (made from the document's own heading, so uploading the
    same CV twice replaces it rather than adding a near-duplicate).
    """

    __tablename__ = "resumes"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    profile: Mapped[str] = mapped_column(String(40))
    slug: Mapped[str] = mapped_column(String(60))
    label: Mapped[str] = mapped_column(String(120))
    #: What the browser called the file. Shown, never used as a path.
    filename: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now, onupdate=_now)

    chunks: Mapped[list[ResumeChunk]] = relationship(
        back_populates="resume", cascade="all, delete-orphan", order_by="ResumeChunk.chunk_index"
    )

    __table_args__ = (
        UniqueConstraint("owner_id", "profile", "slug", name="uq_resume_owner_profile_slug"),
    )


class ResumeChunk(Owned, Base):
    """One searchable passage of a CV, with its embedding.

    The vector is stored as raw float32 bytes rather than in a vector index.
    One person's CVs are a few dozen passages: comparing a query against all
    of them exactly takes well under a millisecond, and an approximate index
    (pgvector's HNSW) earns its keep at hundreds of thousands. The same column
    type also works on SQLite, so the local mode and the tests run this exact
    code. `embedding_model` says which model made the vector; one made by a
    different model is not comparable and is rebuilt (`rag.personal`).
    """

    __tablename__ = "resume_chunks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    resume_id: Mapped[str] = mapped_column(ForeignKey("resumes.id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column()
    text: Mapped[str] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(String(200), default=None)
    embedding: Mapped[bytes] = mapped_column(LargeBinary)
    embedding_model: Mapped[str] = mapped_column(String(200))

    resume: Mapped[Resume] = relationship(back_populates="chunks")

    __table_args__ = (Index("ix_resume_chunks_resume", "resume_id", "chunk_index"),)


class SavedDocument(Owned, Base):
    """A tailored CV or cover letter its owner approved.

    Stored as the Markdown the model wrote; the Word file is rendered from it
    when it is downloaded. A server in the cloud has no disk worth writing to -
    a container's files vanish when it restarts - and a row is also what makes
    the document private to its owner, which a shared output folder was not.
    """

    __tablename__ = "saved_documents"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    profile: Mapped[str] = mapped_column(String(40))
    language: Mapped[str] = mapped_column(String(8), default="en")
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    job_label: Mapped[str] = mapped_column(String(400))
    #: The download's file name without extension: `cv_devops_bosch-devops`.
    stem: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    __table_args__ = (Index("ix_saved_documents_created", "created_at"),)


class TargetRole(Owned, Base):
    """A role its owner is aiming for, in their own words, and the pack it uses.

    "Senior Backend Engineer" or "Werkstudent Data Analytics" - free text,
    because people name their goals in ways no fixed list anticipates. Each
    maps to one expert pack (`core.types.Profile`) for its specialist notes,
    job sorting and interview topics, or to `general` when none fits. The
    packs of a user's roles are the tracks the pages offer them.
    """

    __tablename__ = "target_roles"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    profile: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)

    __table_args__ = (UniqueConstraint("owner_id", "title", name="uq_role_owner_title"),)


class UsageDay(Owned, Base):
    """How many model calls one account made on one day (UTC).

    The free daily allowance is counted here rather than in the usage log
    (`core/usage.py`), because the log is per server and this has to be per
    account - and on Supabase it has to survive the container restarting.
    One row per account per day; old rows are harmless and tiny.
    """

    __tablename__ = "usage_days"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    #: ISO date, "2026-10-02".
    day: Mapped[str] = mapped_column(String(10))
    calls: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[float] = mapped_column(default=0.0)

    __table_args__ = (UniqueConstraint("owner_id", "day", name="uq_usage_owner_day"),)


class AgentRun(Owned, Base):
    """One day's run of the daily job agent for one account (`agent/daily.py`).

    At most one per account per day, whether the scheduler started it or the
    person pressed Run now: the agent's model budget is per day, and a second
    run would only re-score what the first already did. `steps` is the run's
    own account of itself - every step done, skipped or failed, with the
    reason - stored as JSON because the page shows it as it was, not as a
    query over it.
    """

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    #: ISO date (UTC), "2026-10-02".
    day: Mapped[str] = mapped_column(String(10))
    #: "schedule" or "manual".
    trigger: Mapped[str] = mapped_column(String(16))
    #: "running", "done", "skipped" or "failed".
    status: Mapped[str] = mapped_column(String(16))
    steps: Mapped[str] = mapped_column(Text, default="[]")
    #: The strongest matches, as JSON: job id, title, company, score, verdict.
    matches: Mapped[str] = mapped_column(Text, default="[]")
    fetched: Mapped[int] = mapped_column(default=0)
    added: Mapped[int] = mapped_column(default=0)
    scored: Mapped[int] = mapped_column(default=0)
    strong: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)

    __table_args__ = (UniqueConstraint("owner_id", "day", name="uq_agent_run_owner_day"),)


class AgentSetting(Owned, Base):
    """Whether the daily job agent runs for this account. No row means on."""

    __tablename__ = "agent_settings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    enabled: Mapped[bool] = mapped_column(default=True)

    __table_args__ = (UniqueConstraint("owner_id", name="uq_agent_setting_owner"),)


class OperatorLimits(Base):
    """The spending limits the operator set on the operator page.

    **Not `Owned`, on purpose:** these are the service's limits, not one
    account's data, and every account's calls read them. One row (`id = 1`);
    an empty column means "the value in the settings" (`CC_DAILY_MODEL_CALLS`,
    `CC_ECONOMY_AT_PERCENT`, `CC_ECONOMY_MODEL`), so a fresh database behaves
    exactly as the deployment was configured.

    Written only by the operator route, on a plain connection. On Supabase the
    application role may read this table and nothing more (`storage.postgres`),
    so a bug in any per-account route still cannot change it.

    The monthly ceiling is deliberately not here. A budget that can be raised
    from inside the application it restrains is not a budget; it stays in the
    deployment settings, with the hard limit on the OpenRouter key behind it.
    """

    __tablename__ = "operator_limits"

    id: Mapped[int] = mapped_column(primary_key=True)
    daily_model_calls: Mapped[int | None] = mapped_column(default=None)
    economy_at_percent: Mapped[int | None] = mapped_column(default=None)
    economy_model: Mapped[str | None] = mapped_column(String(120), default=None)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=_now, onupdate=_now)
