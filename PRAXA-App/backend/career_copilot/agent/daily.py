"""The daily job agent: new postings found and scored for you each morning.

Capstone phase 4. Every other agent in PRAXA waits to be asked - the chat loop
answers a question, the writer drafts when you press the button. This one acts
on its own schedule, once a day per account, in five steps:

1. **Check** - is it switched on, and is there a CV for at least one target
   role? Without a CV there is nothing to score against, and a score against
   nothing would be a confident number with no evidence behind it.
2. **Fetch** - new postings from the public job boards for the account's
   tracks, exactly as the Jobs page's Fetch button does (`jobs.sync`).
3. **Pre-rank** - every unscored posting from the last two weeks, ranked by how
   many of the CV's words it shares. Free and quick, and only a sieve: it
   decides which postings are worth a model call, never what they score.
4. **Score** - the closest ones (`CC_AGENT_DAILY_SCORES`, default 10) go
   through the same fit scorer as the Score button (`tools.fit`), with the same
   prompt and rules, so a score means the same thing however it was made.
5. **Report** - the strong matches (70% and up) with the scorer's verdict.
6. **Study packs** - for applications past *interested* with none yet, up to
   two a day: what to read for the interview and a quiz on it (`tools/study.py`).
7. **Follow-ups** - which tracked applications want a nudge today (a date
   the person set has come, or no news ten days after applying). SQL only.

**Your priorities** (what matters to you, on the Applications page) are the
same rule as "Should I apply?" (`core.decision`), with only what is known for
free: the job board's place, Remotive being remote-only, and facts already read
for a posting. No extra model call. A posting that breaks a **must** is left out
before scoring - but only on a clear break: a board city outside yours is not
one when the posting mentions remote or home-office work, and anything not
known never counts against a posting. Everything else known to go against
your priorities stays in, flagged on its match.

**Its own budget.** The agent's calls are made inside `allowance.agent_calls`,
so they do not use up the person's own daily calls - they did not make them.
The agent is capped by its own number instead, and the cost of every call is
still recorded against the account's day, which is what the server's monthly
ceiling adds up. The monthly ceiling and the key's own limit stand behind it
exactly as for any other call.

**Nothing fails silently.** Each step is recorded as done, skipped or failed,
with the reason in words, and the Home page shows that record as it is. A job
board that is down fails its own line, not the run; a scoring call that fails
is counted, not hidden.

**Once a day.** One run per account per day (UTC), enforced by a unique
constraint, whether the scheduler or Run now started it - a second run would
only re-score what the first one already scored. The exception is a run that
stopped at the check (switched off, no target role, no CV): it fetched and
scored nothing, so it does not use up the day - Run now is offered again, and
the next scheduled call tries again, once the missing piece is there.

**A track with no CV of its own** is scored against the account's General CV
(`tools._shared.load_resume`), and the check says so.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from career_copilot.core.config import get_settings
from career_copilot.core.decision import Facts, Priorities, decide
from career_copilot.core.errors import BudgetExceededError, CopilotError
from career_copilot.core.logging import get_logger
from career_copilot.core.packs import pack
from career_copilot.core.session import use_session
from career_copilot.core.types import Profile
from career_copilot.core.usage import new_session_id
from career_copilot.jobs import SOURCES, get_source
from career_copilot.jobs.sync import sync_for_account
from career_copilot.storage import allowance, tracker
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import roles as roles_repo
from career_copilot.storage import study as study_repo
from career_copilot.storage.db import StorageError, get_engine, init_db, session_scope
from career_copilot.storage.models import AgentRun, AgentSetting, Job, Resume
from career_copilot.storage.owner import LOCAL_OWNER, acting_as
from career_copilot.tools import study
from career_copilot.tools._shared import load_resume, uses_general_cv
from career_copilot.tools.fit import score_posting

__all__ = [
    "CANDIDATE_DAYS",
    "FETCH_LIMIT",
    "SKIPPED",
    "STRONG",
    "STUDY_PACKS_PER_DAY",
    "BatchReport",
    "Match",
    "Step",
    "broken_musts",
    "flags_for",
    "is_enabled",
    "known_facts",
    "latest_run",
    "overlap",
    "owners_due",
    "ran_today",
    "run_due",
    "run_today",
    "set_enabled",
    "today",
]

log = get_logger(__name__)

StepStatus = Literal["done", "skipped", "failed"]

#: A run's status when it stopped at the check, before anything was fetched.
SKIPPED = "skipped"

#: A score at or above this is a strong match - the same line the Jobs page draws.
STRONG = 0.7
#: How far back an unscored posting is still worth scoring.
CANDIDATE_DAYS = 14
#: Postings asked of each board per run, as the Jobs page's Fetch does.
FETCH_LIMIT = 30
#: How many matches the report keeps.
_REPORTED = 5
#: How many due follow-ups the step names; the rest are counted.
_FOLLOW_UPS_NAMED = 3
#: Study packs the agent prepares a day, two model calls each.
STUDY_PACKS_PER_DAY = 2
_STUDY_STATUSES = frozenset({"applied", "screening", "interview"})

_WORD = re.compile(r"[a-zäöüß][a-zäöüß0-9+#.-]{2,}", re.IGNORECASE)
_COMMON = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "you",
        "your",
        "our",
        "are",
        "will",
        "that",
        "this",
        "from",
        "have",
        "has",
        "not",
        "but",
        "all",
        "can",
        "who",
        "what",
        "when",
        "where",
        "which",
        "their",
        "they",
        "them",
        "into",
        "over",
        "more",
        "such",
        "also",
        "about",
        "than",
        "other",
        "some",
        "any",
        "each",
        "per",
        "via",
        "etc",
        "und",
        "der",
        "die",
        "das",
        "mit",
        "für",
        "von",
        "wir",
        "sie",
        "ist",
        "ein",
        "eine",
        "zu",
        "im",
        "in",
        "auf",
        "bei",
        "als",
        "oder",
        "sowie",
        "werden",
        "wird",
        "sind",
        "dein",
        "deine",
        "ihre",
        "unsere",
    }
)


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    status: StepStatus
    detail: str
    seconds: float = 0.0


@dataclass(frozen=True)
class Match:
    job_id: str
    title: str
    company: str
    score: float
    verdict: str
    #: What known about it goes against the person's priorities, in words.
    #: Runs stored before this field existed load with none.
    flags: tuple[str, ...] = ()


@dataclass
class _Run:
    priorities: Priorities = field(default_factory=Priorities)
    facts: dict[str, Facts] = field(default_factory=dict)
    steps: list[Step] = field(default_factory=list)
    matches: list[Match] = field(default_factory=list)
    fetched: int = 0
    added: int = 0
    scored: int = 0


@dataclass(frozen=True)
class BatchReport:
    """What one call from the scheduler got through."""

    ran: int
    remaining: int


def today() -> str:
    return datetime.now(UTC).date().isoformat()


# ------------------------------------------------------------------ the switch


def is_enabled() -> bool:
    """On unless this account switched it off."""
    with session_scope() as session:
        setting = session.scalar(select(AgentSetting))
        return True if setting is None else bool(setting.enabled)


def set_enabled(enabled: bool) -> None:
    with session_scope() as session:
        setting = session.scalar(select(AgentSetting))
        if setting is None:
            session.add(AgentSetting(enabled=enabled))
        else:
            setting.enabled = enabled


# ------------------------------------------------------------------ reading runs


def run_today() -> AgentRun | None:
    with session_scope() as session:
        run = session.scalar(select(AgentRun).where(AgentRun.day == today()))
        if run is not None:
            session.expunge(run)
        return run


def ran_today() -> bool:
    """Whether today's run is spent. A run that stopped at the check is not:
    it did nothing, so it is no reason to wait until tomorrow."""
    run = run_today()
    return run is not None and run.status != SKIPPED


def latest_run() -> AgentRun | None:
    with session_scope() as session:
        run = session.scalar(select(AgentRun).order_by(AgentRun.started_at.desc()).limit(1))
        if run is not None:
            session.expunge(run)
        return run


def steps_of(run: AgentRun) -> list[Step]:
    return [Step(**item) for item in json.loads(run.steps or "[]")]


def matches_of(run: AgentRun) -> list[Match]:
    out: list[Match] = []
    for item in json.loads(run.matches or "[]"):
        item["flags"] = tuple(item.get("flags") or ())
        out.append(Match(**item))
    return out


# ------------------------------------------------------------------ pre-ranking


def _terms(text: str) -> set[str]:
    return {word.lower() for word in _WORD.findall(text)} - _COMMON


def overlap(cv_text: str, posting_text: str) -> float:
    """How much of a posting's vocabulary the CV shares - a sieve, not a score.

    Shared words over the square root of the posting's distinct words, so a
    long posting does not win by being long and a two-line one does not win by
    being short. Deterministic and free: its only job is to choose which
    postings the model spends calls on.
    """
    posting = _terms(posting_text)
    if not posting:
        return 0.0
    return float(len(posting & _terms(cv_text))) / math.sqrt(len(posting))


# ------------------------------------------------------------------ priorities

_REMOTE_WORDS = re.compile(
    r"\bremote\b|home[- ]?office|work from home|mobiles? arbeiten|telearbeit",
    re.IGNORECASE,
)


def known_facts(job: Job, stored: Facts | None) -> Facts:
    """What is known about a posting without a model call.

    Facts already read for it ("Should I apply?") win. Otherwise only the
    place: Remotive is remote-only by definition, and another board's location
    counts as the workplace unless the posting mentions remote or home-office
    work - then the place is treated as unknown rather than risk leaving out a
    job that can be done from anywhere.
    """
    if stored is not None:
        return stored
    if job.source == "remotive":
        return Facts(work_mode="remote")
    if not job.location or _REMOTE_WORDS.search(f"{job.title}\n{job.description}"):
        return Facts()
    return Facts(city=job.location[:120])


def broken_musts(fit: float | None, facts: Facts, priorities: Priorities) -> list[str]:
    """The musts this posting clearly breaks, by label. Unknown never breaks one."""
    decision = decide(fit, facts, priorities)
    return [c.label for c in decision.criteria if c.must and c.applies and c.score == 0.0]


def flags_for(fit: float, facts: Facts, priorities: Priorities) -> tuple[str, ...]:
    """What is known to go against the person's priorities, in words."""
    decision = decide(fit, facts, priorities)
    return tuple(
        f"{c.label}: {c.detail}" for c in decision.criteria if c.applies and c.score == 0.0
    )


# ------------------------------------------------------------------ one run


def _timed(
    run: _Run, key: str, label: str, started: float, status: StepStatus, detail: str
) -> None:
    run.steps.append(Step(key, label, status, detail, round(monotonic() - started, 1)))


def _scorable_tracks() -> tuple[list[Profile], str]:
    """The tracks with a CV to score against, and what to say if there are none."""
    # General is a track like the packs when the person has a role outside
    # every pack: its postings are fetched by the role's own title and scored
    # against the General CV (`jobs.sync.sync_role_titles`). A General CV with
    # no such role - a spare CV on the shelf - is not a reason to score.
    general = bool(roles_repo.general_titles())
    tracks = [track for track in roles_repo.tracks() if track is not Profile.GENERAL or general]
    if not tracks:
        return [], "No target role yet - name one on the Your CVs page."
    scorable: list[Profile] = []
    for track in tracks:
        try:
            load_resume(track)
        except CopilotError:
            continue
        scorable.append(track)
    if not scorable:
        return [], "No CV for your target roles yet - upload one on the Your CVs page."
    return scorable, ""


def _fetch(run: _Run, tracks: list[Profile]) -> None:
    started = monotonic()
    failed: list[str] = []
    for name in sorted(SOURCES):
        try:
            report = sync_for_account(
                get_source(name),
                tracks=tracks,
                general_titles=roles_repo.general_titles(),
                limit=FETCH_LIMIT,
            )
        except CopilotError as exc:
            log.warning(
                "daily agent: job source failed", extra={"source": name, "detail": exc.detail}
            )
            failed.append(name)
            continue
        run.fetched += report.fetched
        run.added += report.added
    detail = f"{run.fetched} postings from the job boards, {run.added} new."
    if failed:
        detail += f" Not reachable today: {', '.join(failed)}."
    status: StepStatus = "failed" if len(failed) == len(SOURCES) else "done"
    _timed(run, "fetch", "Fetch new postings", started, status, detail)


def _pick(run: _Run, tracks: list[Profile], budget: int) -> tuple[list[Job], int, int]:
    """The unscored postings closest to the CV, how many were considered, and
    how many were left out for clearly breaking a must."""
    cv_text = {track: load_resume(track) for track in tracks}
    unscored = [
        job
        for job in jobs_repo.search_jobs(
            profiles=tracks, posted_since_days=CANDIDATE_DAYS, limit=500
        )
        if job.fit_score is None and job.profile
    ]
    stored = tracker.facts_by_job([job.id for job in unscored])
    run.facts = {job.id: known_facts(job, stored.get(job.id)) for job in unscored}
    candidates = [
        job
        for job in unscored
        # The fit is not known yet, so only the other musts can rule one out here.
        if not broken_musts(None, run.facts[job.id], run.priorities)
    ]
    ranked = sorted(
        candidates,
        key=lambda job: overlap(
            cv_text[Profile(job.profile or "")], f"{job.title}\n{job.description}"
        ),
        reverse=True,
    )
    return ranked[:budget], len(candidates), len(unscored) - len(candidates)


def _score(run: _Run, picked: list[Job]) -> None:
    started = monotonic()
    failed = 0
    stopped = ""
    with allowance.agent_calls(), use_session(new_session_id()):
        for job in picked:
            try:
                report = score_posting(
                    Profile(job.profile or ""), job.description or "", job_id=job.id
                )
            except BudgetExceededError:
                stopped = " Stopped early: the monthly spending ceiling is reached."
                break
            except CopilotError as exc:
                log.warning(
                    "daily agent: scoring failed", extra={"job_id": job.id, "detail": exc.detail}
                )
                failed += 1
                continue
            run.scored += 1
            facts = run.facts.get(job.id, Facts())
            run.matches.append(
                Match(
                    job.id,
                    job.title,
                    job.company,
                    report.score,
                    report.verdict,
                    flags_for(report.score, facts, run.priorities),
                )
            )
    detail = (
        f"{run.scored} scored against your CV"
        + (f", {failed} could not be" if failed else "")
        + "."
    )
    status: StepStatus = "failed" if run.scored == 0 else "done"
    _timed(run, "score", "Score the closest ones", started, status, detail + stopped)


def _execute(run: _Run) -> None:
    started = monotonic()
    if not is_enabled():
        _timed(
            run,
            "check",
            "Check",
            started,
            "skipped",
            "Switched off - turn it back on in the Daily job agent card, on Home or Jobs.",
        )
        return
    _find_and_score(run, started)
    _study_packs(run)
    _follow_ups(run)


def _study_packs(run: _Run) -> None:
    """Prepare a study pack for applications that have moved past *interested*.

    The agent at work after "applied": the person sent the application, so
    the next thing worth doing is preparing for the interview. Up to
    `STUDY_PACKS_PER_DAY` a day, from the agent's own budget, two calls each.
    Recorded only when there was something to prepare.
    """
    started = monotonic()
    have = study_repo.job_ids_with_packs()
    due = [
        row
        for row in tracker.list_rows()
        if row.status in _STUDY_STATUSES and row.job.id not in have
    ][:STUDY_PACKS_PER_DAY]
    if not due:
        return
    made: list[str] = []
    failed = 0
    stopped = ""
    with allowance.agent_calls(), use_session(new_session_id()):
        for row in due:
            try:
                study.build_pack(row.job)
            except BudgetExceededError:
                stopped = " Stopped early: the monthly spending ceiling is reached."
                break
            except CopilotError as exc:
                log.warning(
                    "daily agent: study pack failed",
                    extra={"job_id": row.job.id, "detail": exc.detail},
                )
                failed += 1
                continue
            made.append(row.job.company)
    detail = (
        ("Prepared for: " + ", ".join(made) + "." if made else "None prepared.")
        + (f" {failed} failed." if failed else "")
        + stopped
    )
    status: StepStatus = "failed" if not made and (failed or stopped) else "done"
    _timed(run, "study", "Study packs", started, status, detail)


def _follow_ups(run: _Run) -> None:
    """Which tracked applications want a nudge today. SQL only - free.

    Recorded only when something is tracked: an account that tracks nothing
    has no follow-ups, and a line saying so on every run is noise.
    """
    started = monotonic()
    rows = [row for row in tracker.list_rows() if row.status not in tracker.CLOSED]
    if not rows:
        return
    due = [(row, row.follow_up) for row in rows]
    named = [f"{row.job.company} - {reason}" for row, reason in due if reason]
    detail = (
        f"{len(named)} due: " + "; ".join(named[:_FOLLOW_UPS_NAMED])
        if named
        else f"Nothing due across {len(rows)} open application(s)."
    )
    if len(named) > _FOLLOW_UPS_NAMED:
        detail += f"; and {len(named) - _FOLLOW_UPS_NAMED} more on the Applications page."
    _timed(run, "followups", "Follow-ups", started, "done", detail)


def _find_and_score(run: _Run, started: float) -> None:
    tracks, reason = _scorable_tracks()
    if not tracks:
        _timed(run, "check", "Check", started, "skipped", reason)
        return
    run.priorities = tracker.get_priorities()
    names = ", ".join(
        pack(track).label + (" (using your General CV)" if uses_general_cv(track) else "")
        for track in tracks
    )
    _timed(run, "check", "Check", started, "done", f"A CV to score against for: {names}.")

    _fetch(run, tracks)

    started = monotonic()
    budget = get_settings().agent_daily_scores
    picked, considered, left_out = _pick(run, tracks, budget)
    musts = (
        f" {left_out} left out: they clearly break a must in your priorities." if left_out else ""
    )
    if not picked:
        _timed(
            run,
            "rank",
            "Pre-rank",
            started,
            "done",
            "Nothing new and unscored to look at." + musts,
        )
        run.steps.append(Step("score", "Score the closest ones", "skipped", "Nothing to score."))
        return
    _timed(
        run,
        "rank",
        "Pre-rank",
        started,
        "done",
        f"{considered} unscored postings from the last {CANDIDATE_DAYS} days; "
        f"the {len(picked)} closest to your CV go to the model." + musts,
    )

    _score(run, picked)

    run.matches.sort(key=lambda match: match.score, reverse=True)
    strong = [match for match in run.matches if match.score >= STRONG]
    flagged = sum(1 for match in strong if match.flags)
    detail = (
        f"{len(strong)} strong match{'es' if len(strong) != 1 else ''} ({STRONG:.0%} and up)."
        + (
            f" {flagged} of them {'goes' if flagged == 1 else 'go'} against something"
            " in your priorities - see the flags."
            if flagged
            else ""
        )
        if run.scored
        else "No scores today."
    )
    run.steps.append(Step("report", "Report", "done", detail))


def _start_row(trigger: str) -> AgentRun | None:
    """Claim today's run for this account, or None if it is already claimed."""
    row = AgentRun(id=uuid.uuid4().hex[:16], day=today(), trigger=trigger, status="running")
    try:
        with session_scope() as session:
            session.add(row)
    except (IntegrityError, StorageError):
        return None
    return row


def _reclaim_skipped(trigger: str) -> AgentRun | None:
    """Start again in today's row if today's run stopped at the check.

    The row is reused rather than deleted and re-added: the one-run-a-day
    constraint stays exactly as it is, and the row lock on Postgres means two
    presses of Run now at once still make one run.
    """
    with session_scope() as session:
        row = session.scalar(
            select(AgentRun)
            .where(AgentRun.day == today(), AgentRun.status == SKIPPED)
            .with_for_update()
        )
        if row is None:
            return None
        row.status = "running"
        row.trigger = trigger
        row.steps = "[]"
        row.matches = "[]"
        row.fetched = row.added = row.scored = row.strong = 0
        row.started_at = datetime.now(UTC)
        row.finished_at = None
        session.flush()
        session.expunge(row)
        return row


def _finish_row(row_id: str, run: _Run, status: str) -> AgentRun:
    with session_scope() as session:
        row = session.get(AgentRun, row_id)
        if row is None:
            raise StorageError(f"agent run {row_id} vanished")
        row.status = status
        row.steps = json.dumps([asdict(step) for step in run.steps])
        row.matches = json.dumps([asdict(match) for match in run.matches[:_REPORTED]])
        row.fetched = run.fetched
        row.added = run.added
        row.scored = run.scored
        row.strong = sum(1 for match in run.matches if match.score >= STRONG)
        row.finished_at = datetime.now(UTC)
        session.flush()
        session.expunge(row)
        return row


def run_for_current_owner(trigger: str = "manual") -> tuple[AgentRun, bool]:
    """Run today's agent for the signed-in account, unless it already ran.

    Returns the run and whether this call started it. A run that is already
    there - finished, or still going in another request - is returned as is.
    """
    init_db()
    row = _start_row(trigger) or _reclaim_skipped(trigger)
    if row is None:
        existing = run_today()
        if existing is None:
            raise StorageError("today's agent run is claimed but cannot be read")
        return existing, False

    run = _Run()
    status = "failed"
    try:
        _execute(run)
        skipped = bool(run.steps) and run.steps[0].status == "skipped"
        status = SKIPPED if skipped else "done"
    except CopilotError as exc:
        run.steps.append(Step("error", "Stopped", "failed", exc.user_message))
        log.warning("daily agent failed", extra={"detail": exc.detail})
    finally:
        finished = _finish_row(row.id, run, status)
    log.info(
        "daily agent finished",
        extra={"status": status, "scored": run.scored, "trigger": trigger},
    )
    return finished, True


# ------------------------------------------------------------------ the schedule


def owners_due() -> list[str]:
    """Accounts with a CV and no run today that did something. Read across accounts on purpose.

    The scheduler acts for everyone, so this is the one place that lists
    accounts: on a plain connection, outside the owner filter, and returning
    owner ids only - never a row's content. Each account's run then happens
    as that account (`acting_as`), with the owner filter and row-level
    security back on for every read and write.
    """
    if not get_settings().auth_required:
        return [] if _ran_locally() else [LOCAL_OWNER]
    day = today()
    try:
        with get_engine().connect() as connection:
            with_cv = set(connection.scalars(select(Resume.owner_id).distinct()))
            done = set(
                connection.scalars(
                    select(AgentRun.owner_id).where(AgentRun.day == day, AgentRun.status != SKIPPED)
                )
            )
    except SQLAlchemyError as exc:
        raise StorageError(f"could not list the accounts due ({type(exc).__name__})") from None
    return sorted(with_cv - done)


def _ran_locally() -> bool:
    with acting_as(LOCAL_OWNER):
        return ran_today()


def run_due(*, time_budget_seconds: float = 200.0) -> BatchReport:
    """Run every account that is due, until the time budget is spent.

    Cloud Run cuts a request off after five minutes, and a run takes a minute
    or so. So the scheduler calls this several times each morning, and each
    call carries on where the last one stopped: an account that has run today
    is no longer due.
    """
    init_db()
    started = monotonic()
    due = owners_due()
    ran = 0
    for owner in due:
        # Checked between accounts, never before the first: every call
        # finishes at least one, so the morning always makes progress.
        if ran and monotonic() - started > time_budget_seconds:
            break
        with acting_as(owner):
            run_for_current_owner("schedule")
        ran += 1
    return BatchReport(ran=ran, remaining=len(due) - ran)
