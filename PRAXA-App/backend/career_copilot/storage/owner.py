"""Whose data a piece of code is reading and writing.

Every stored row belongs to one account. Rather than pass an owner through
every function from the route down to the repository - forty signatures, and
one forgotten argument away from a leak - the owner is set once, where the
request is let in (`api.auth.current_user`), and read here, at the bottom,
where the rows are. `storage.db` then applies it to every statement.

**It fails closed.** With sign-in on, code that runs with no owner set gets a
`StorageError`, not somebody's data and not an empty "local" account. With
sign-in off - a laptop with no Supabase project, and the test suite - there is
one user, called `LOCAL_OWNER`, and every row belongs to it.

Code that runs outside a request - a script, later the daily agent that
fetches jobs for each user - says whose data it is working on with
`acting_as(owner_id)`.

A `ContextVar` rather than a global, because the server handles many requests
at once: each one runs in its own context, and `asyncio.to_thread` and
FastAPI's thread pool copy that context into the thread doing the work.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from career_copilot.core.config import get_settings
from career_copilot.core.errors import CopilotError

__all__ = [
    "LOCAL_OWNER",
    "OwnerMissingError",
    "acting_as",
    "current_owner",
    "owned_id",
    "set_owner",
]

#: The one owner when sign-in is off. Also what every row in a database from
#: before accounts existed belongs to.
LOCAL_OWNER = "local"

_OWNER: ContextVar[str | None] = ContextVar("praxa_owner", default=None)


class OwnerMissingError(CopilotError):
    """Code reached the database without knowing whose data it was for."""

    user_message = "Your saved data could not be read or updated."


def set_owner(owner_id: str) -> None:
    """Make `owner_id` the owner for the rest of the current request.

    Not reset afterwards: the request's context ends with the request, and
    resetting it early would strip the owner from the work a streamed answer
    does after the route has returned.
    """
    if not owner_id.strip():
        raise OwnerMissingError("refused an empty owner id")
    _OWNER.set(owner_id)


@contextmanager
def acting_as(owner_id: str) -> Iterator[None]:
    """Work on `owner_id`'s data inside the block - for code outside a request."""
    if not owner_id.strip():
        raise OwnerMissingError("refused an empty owner id")
    token = _OWNER.set(owner_id)
    try:
        yield
    finally:
        _OWNER.reset(token)


def current_owner() -> str:
    """The owner of every row read or written right now.

    Raises `OwnerMissingError` when sign-in is on and nobody set one.
    """
    owner = _OWNER.get()
    if owner is not None:
        return owner
    if not get_settings().auth_required:
        return LOCAL_OWNER
    raise OwnerMissingError("no signed-in user for this database access")


def owned_id(natural_id: str) -> str:
    """A row id that is unique per owner, for rows whose id comes from content.

    A job's id is a fingerprint of company, title and place, so two users who
    fetch the same posting compute the same one - and one table cannot hold it
    twice. Mixing the owner in gives each of them their own row. The local
    owner keeps the plain fingerprint, so a database from before accounts
    existed keeps its ids.
    """
    owner = current_owner()
    if owner == LOCAL_OWNER:
        return natural_id
    digest = hashlib.sha256(f"{owner}:{natural_id}".encode()).hexdigest()
    return digest[: len(natural_id)]
