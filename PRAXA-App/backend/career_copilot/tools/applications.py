"""The application tracker, as tools the agent can use.

Three tools for jobs mode:

- `list_applications` - the tracker as text: status, dates, next step, which
  follow-ups are due, and today's date so "Friday" can become a real date.
- `update_application` - record what the user said: a dated note, the next
  step, the follow-up date, the day they applied. The status still moves
  only through `set_application_status`, on the user's word.
- `decide_application` - "Should I apply?": the posting's facts (read once by
  a model and kept) and the CV fit, put through the fixed rule in
  `core.decision` with the user's own priorities.

`decide_job` is the shared core; the API's decide button calls the same code,
so the page and the agent can never disagree about a verdict.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from pydantic import BaseModel, Field, field_validator

from career_copilot.core.decision import Decision, Facts, decide
from career_copilot.core.errors import ToolError
from career_copilot.core.types import ApplicationStatus, Profile
from career_copilot.storage import jobs as jobs_repo
from career_copilot.storage import tracker
from career_copilot.storage.db import StorageError
from career_copilot.storage.models import Job
from career_copilot.tools.base import Tool
from career_copilot.tools.fit import score_posting
from career_copilot.tools.posting_facts import facts_for

__all__ = [
    "DecidedJob",
    "decide_application",
    "decide_job",
    "list_applications",
    "render_decision",
    "update_application",
]

_NOTE_PREVIEW = 160


# ------------------------------------------------------------------ deciding


@dataclass(frozen=True)
class DecidedJob:
    job: Job
    facts: Facts
    fit: float | None
    decision: Decision


def decide_job(job: Job, *, refresh: bool = False, score_fit: bool = True) -> DecidedJob:
    """Facts (stored, or read now) + fit (stored, or scored now) -> the rule.

    Costs nothing when both are stored, one call for the facts of a new
    posting, and one more to score its fit when it was never scored and has a
    track to score against. A posting with no track keeps an unknown fit, and
    the rule caps it at Maybe rather than guessing.
    """
    facts = facts_for(job, refresh=refresh)
    fit = job.fit_score
    unscored = ""
    if fit is None and score_fit and job.profile:
        try:
            fit = score_posting(Profile(job.profile), job.description or "", job_id=job.id).score
        except ToolError:
            # Most often: no CV for this track yet. The rest of the decision
            # still stands; the fit stays unknown and the reason says so. The
            # error's own detail is logged by the scorer, never shown.
            unscored = (
                "CV fit could not be scored - check there is a CV for this track on Your CVs."
            )
    decision = decide(fit, facts, tracker.get_priorities())
    if unscored:
        decision = replace(decision, reasons=[*decision.reasons, unscored])
    return DecidedJob(job, facts, fit, decision)


def render_decision(decided: DecidedJob) -> str:
    d = decided.decision
    lines = [
        f"Should I apply? {decided.job.title} - {decided.job.company} (id={decided.job.id})",
        f"Verdict: {d.verdict.upper()}"
        + (f" (score {d.score}/100)" if d.score is not None else ""),
        "",
        "Reasons:",
        *(f"  - {reason}" for reason in d.reasons),
        "",
        "Criteria (weight 0-3; 'must' means a deal-breaker):",
    ]
    for c in d.criteria:
        if not c.applies:
            lines.append(f"  - {c.label}: not counted - {c.detail}")
            continue
        score = "unknown" if c.score is None else f"{round(c.score * 100)}%"
        must = ", must" if c.must else ""
        lines.append(f"  - {c.label} (weight {c.weight}{must}): {score} - {c.detail}")
    return "\n".join(lines)


# ------------------------------------------------------------------ tools


class ListApplicationsArgs(BaseModel):
    status: ApplicationStatus | None = Field(
        default=None, description="Only applications at this stage."
    )
    due_only: bool = Field(default=False, description="Only those with a follow-up due today.")


def _row_text(row: tracker.TrackedRow) -> str:
    job = row.job
    head = f"- {job.title} - {job.company} (id={job.id}) | status={row.status}"
    bits = []
    if row.applied_on:
        bits.append(f"applied {row.applied_on}")
    if row.next_step:
        bits.append(f"next: {row.next_step}")
    if row.follow_up_on:
        bits.append(f"follow up {row.follow_up_on}")
    if job.fit_score is not None:
        bits.append(f"fit {round(job.fit_score * 100)}%")
    if row.facts is not None:
        decision = decide(job.fit_score, row.facts, tracker.get_priorities())
        bits.append(f"decision {decision.verdict}")
    if row.documents:
        bits.append("documents: " + ", ".join(doc.stem for doc in row.documents))
    lines = [head + (" | " + " | ".join(bits) if bits else "")]
    due = row.follow_up
    if due:
        lines.append(f"  FOLLOW-UP DUE: {due}")
    if row.note:
        note = " ".join(row.note.split())
        lines.append(f"  note: {note[:_NOTE_PREVIEW]}{'...' if len(note) > _NOTE_PREVIEW else ''}")
    return "\n".join(lines)


def _run_list(args: ListApplicationsArgs) -> str:
    today = tracker.today()
    rows = tracker.list_rows(args.status)
    if args.due_only:
        rows = [row for row in rows if row.follow_up]
    header = f"Today is {today.isoformat()} ({today.strftime('%A')})."
    if not rows:
        return header + "\nNo tracked applications match."
    due = sum(1 for row in rows if row.follow_up)
    return (
        f"{header}\n{len(rows)} tracked application(s), {due} with a follow-up due:\n"
        + "\n".join(_row_text(row) for row in rows)
    )


class UpdateApplicationArgs(BaseModel):
    job_id: str = Field(description="The id shown by list_applications or search_jobs.")
    add_note: str | None = Field(
        default=None,
        max_length=1000,
        description="A short note in the user's own words; it is added with today's date.",
    )
    next_step: str | None = Field(
        default=None, max_length=300, description="What happens next, e.g. 'Second interview'."
    )
    follow_up_on: str | None = Field(
        default=None, description="Date to follow up or of the next step, YYYY-MM-DD."
    )
    applied_on: str | None = Field(
        default=None, description="Date the user applied, YYYY-MM-DD, only if they said it."
    )

    @field_validator("follow_up_on", "applied_on")
    @classmethod
    def _iso_day(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        try:
            return tracker.parse_day(value)
        except ValueError as exc:
            raise ValueError("use a date as YYYY-MM-DD") from exc


def _run_update(args: UpdateApplicationArgs) -> str:
    if not any((args.add_note, args.next_step, args.follow_up_on, args.applied_on)):
        raise ToolError("update_application: nothing to change was given")
    try:
        row = tracker.update(
            args.job_id,
            add_note=args.add_note,
            next_step=args.next_step if args.next_step is not None else tracker.KEEP,
            follow_up_on=args.follow_up_on if args.follow_up_on is not None else tracker.KEEP,
            applied_on=args.applied_on if args.applied_on is not None else tracker.KEEP,
        )
    except StorageError as exc:
        raise ToolError(f"update_application: {exc.detail}") from exc
    return "Saved.\n" + _row_text(row)


class DecideApplicationArgs(BaseModel):
    job_id: str = Field(description="The id of a saved posting.")
    refresh: bool = Field(
        default=False, description="Read the posting's facts again instead of using stored ones."
    )


def _run_decide(args: DecideApplicationArgs) -> str:
    job = jobs_repo.get_job(args.job_id)
    if job is None:
        raise ToolError(f"decide_application: no saved posting with id {args.job_id!r}")
    return render_decision(decide_job(job, refresh=args.refresh))


list_applications = Tool(
    name="list_applications",
    description="""
        The user's application tracker: every posting they are pursuing, with
        status, applied date, next step, follow-up date, notes, the documents
        made for it, and which follow-ups are due. Starts with today's date.
        Use it for "what should I follow up on" and before update_application.
    """,
    args_model=ListApplicationsArgs,
    handler=_run_list,
)

update_application = Tool(
    name="update_application",
    description="""
        Record what the user told you about one application: add a dated note,
        set the next step, the follow-up date or the date they applied. Only
        write what the user said - never invent a date or an outcome. Turn
        relative dates ("Friday") into YYYY-MM-DD using today's date. To change
        the status, use set_application_status as well.
    """,
    args_model=UpdateApplicationArgs,
    handler=_run_update,
)

decide_application = Tool(
    name="decide_application",
    description="""
        "Should I apply?" for one saved posting: Apply, Maybe or Skip, worked
        out by a fixed rule from the posting's facts (German, place, pay,
        level), the CV fit and the user's own priorities. Report the verdict
        and the reasons as given; do not change the verdict.
    """,
    args_model=DecideApplicationArgs,
    handler=_run_decide,
)
