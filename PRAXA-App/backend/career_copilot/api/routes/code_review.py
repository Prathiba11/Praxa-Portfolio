"""Code review for interview practice: paste a snippet, get findings.

One model call per review (`tools/code_review.py`). Nothing is stored. Errors
are left to the application's own handlers, so a used-up daily allowance is
the same "come back tomorrow" here as everywhere else.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import Field

from career_copilot.api.schemas import Camel
from career_copilot.core.session import use_session
from career_copilot.core.usage import new_session_id
from career_copilot.tools.code_review import MAX_CHARS, review_code

__all__ = ["router"]

router = APIRouter(tags=["code review"], prefix="/code-review")


class ReviewRequest(Camel):
    code: str = Field(min_length=1, max_length=MAX_CHARS)
    language: str | None = Field(default=None, max_length=40)


class FindingOut(Camel):
    category: Literal["security", "performance", "readability"]
    severity: Literal["high", "medium", "low"]
    line: int | None
    title: str
    explanation: str
    suggestion: str


class ReviewOut(Camel):
    language: str
    summary: str
    findings: list[FindingOut]
    #: What was masked before the code reached the model, by kind.
    masked: list[str]
    lines: int


@router.post("", response_model=ReviewOut)
def review(payload: ReviewRequest) -> ReviewOut:
    """Review one snippet for security, performance and readability. **Calls a model.**"""
    with use_session(new_session_id()):
        result = review_code(payload.code, language=(payload.language or "").strip() or None)
    return ReviewOut(
        language=result.language,
        summary=result.summary,
        findings=[
            FindingOut(
                category=f.category,
                severity=f.severity,
                line=f.line,
                title=f.title,
                explanation=f.explanation,
                suggestion=f.suggestion,
            )
            for f in result.findings
        ],
        masked=result.masked,
        lines=result.lines,
    )
