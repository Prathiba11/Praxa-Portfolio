"""Which model does which job - one table, so nothing picks a model on its own.

Until the capstone one model (`CC_MODEL`) wrote the CV, reviewed it, scored the
posting and scored the interview answer. That is cheap to run and simple to
explain, and it has one real weakness: the reviewer was the same model as the
writer, checking its own kind of writing. A model is most likely to wave
through the mistakes it is most likely to make.

So each job is a **role**, with its own setting:

    answer      CC_MODEL              the chat answer; chosen on the Settings page
    writer      CC_WRITER_MODEL       tailored CVs and cover letters
    critic      CC_CRITIC_MODEL       the second agent that checks every claim
    scorer      CC_SCORER_MODEL       job fit scores (Score button, daily agent)
    interviewer CC_INTERVIEW_MODEL    interview questions, scores and summaries
    grader      CC_GRADER_MODEL       retrieval grading and memory extraction

An empty setting means "the answer model", which keeps a fresh install working
with one key and one model. The critic is the exception: by default it is
**a different model family from the writer** (`DEFAULT_CRITIC`), and
`scripts/evaluate_critic.py` measures whether that is worth it
(`docs/evaluation-critic.md`).

These are developer settings in `.env`, not choices on a page (rule 7). The
Settings page shows the table read-only, so a reviewer can see what does what.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from career_copilot.core.config import Settings, get_settings

__all__ = [
    "DEFAULT_CRITIC",
    "ROLES",
    "Role",
    "RoleName",
    "family",
    "model_for",
    "uses_answer_model",
]

RoleName = Literal["answer", "writer", "critic", "scorer", "interviewer", "grader"]

#: The critic's default: not an OpenAI model, because the default writer is.
#: `evaluate_critic.py` compares it with the alternatives on planted claims.
DEFAULT_CRITIC = "anthropic/claude-haiku-4.5"


@dataclass(frozen=True)
class Role:
    name: RoleName
    label: str
    setting: str
    does: str


ROLES: tuple[Role, ...] = (
    Role("answer", "Answer", "CC_MODEL", "Answers in Chat, from your CVs and the guides."),
    Role("writer", "Writer", "CC_WRITER_MODEL", "Tailors CVs and writes cover letters."),
    Role(
        "critic",
        "Critic",
        "CC_CRITIC_MODEL",
        "Checks every claim in a draft against your CV - a different model from the writer.",
    ),
    Role("scorer", "Job scorer", "CC_SCORER_MODEL", "Scores postings against your CV."),
    Role(
        "interviewer",
        "Interviewer",
        "CC_INTERVIEW_MODEL",
        "Writes interview questions and scores your answers.",
    ),
    Role(
        "grader",
        "Grader",
        "CC_GRADER_MODEL",
        "Judges whether retrieved evidence is enough, and extracts what to remember.",
    ),
)


def _setting(role: RoleName, settings: Settings) -> str:
    return {
        "answer": settings.chat_model,
        "writer": settings.writer_model,
        "critic": settings.critic_model,
        "scorer": settings.scorer_model,
        "interviewer": settings.interview_model,
        "grader": settings.grader_model,
    }[role].strip()


def model_for(role: RoleName, settings: Settings | None = None) -> str:
    """The model id this role uses now. Empty settings fall back to `CC_MODEL`."""
    current = settings or get_settings()
    return _setting(role, current) or current.chat_model


def uses_answer_model(role: RoleName, settings: Settings | None = None) -> bool:
    """True when the role has no model of its own and borrows `CC_MODEL`."""
    current = settings or get_settings()
    return role != "answer" and not _setting(role, current)


def family(model: str) -> str:
    """The provider part of an OpenRouter id: `anthropic/claude-haiku-4.5` -> `anthropic`.

    Two models from the same family were trained the same way and tend to make
    the same mistakes, which is what a cross-model critic is meant to avoid.
    """
    return model.split("/", 1)[0].strip().lower()
