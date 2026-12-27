"""Who may run the service: the operator check.

PRAXA is one deployment shared by every account, so a few things are not any
one account's to change - which model answers everybody, the spending limits,
and the page that shows spending and ratings across accounts. Those belong to
the operator, named by e-mail address in `CC_OPERATOR_EMAILS`.

This came out of the ethics review, and it closed a hole rather than adding a
feature. The Settings page could change the answer model, the temperature and
the answer length **for the whole server**, and in a single-user desktop app
that was the point. Opened to anyone with an e-mail address, it meant any
stranger could switch every account to the most expensive model.

With sign-in off there is one local user, and that user is the operator.
"""

from __future__ import annotations

from fastapi import Request

from career_copilot.core.config import get_settings
from career_copilot.core.errors import ForbiddenError

__all__ = ["is_operator", "require_operator"]


def is_operator(request: Request) -> bool:
    """Whether the person making this request runs the service."""
    settings = get_settings()
    if not settings.auth_required:
        return True
    user = getattr(request.state, "user", None)
    email = getattr(user, "email", None)
    return bool(email) and str(email).strip().lower() in settings.operators


async def require_operator(request: Request) -> None:
    """FastAPI dependency: refuse anyone who is not the operator, with a 403.

    Runs after `current_user`, which the app attaches to every protected
    router first, so a missing sign-in is still a 401 and never reaches here.
    """
    if not is_operator(request):
        raise ForbiddenError("not an operator")
