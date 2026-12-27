"""Repository for target roles, and the tracks they add up to."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from career_copilot.core.logging import get_logger
from career_copilot.core.types import Profile
from career_copilot.storage.db import StorageError, session_scope
from career_copilot.storage.models import Resume, TargetRole
from career_copilot.storage.owner import LOCAL_OWNER, current_owner

__all__ = [
    "MAX_ROLES",
    "ORIGINAL_TRACKS",
    "add",
    "general_titles",
    "list_roles",
    "remove",
    "tracks",
]

log = get_logger(__name__)

#: Enough for a real search - a main goal and a couple of fallbacks - and few
#: enough that every page offering them stays readable.
MAX_ROLES = 6

#: What a machine with sign-in off offers before anyone has chosen a role: the
#: three tracks PRAXA was built around, so a fresh clone works as it always did.
ORIGINAL_TRACKS = (Profile.AUTOMOTIVE_CYBER, Profile.DEVOPS, Profile.AI_ENG)


def list_roles() -> list[TargetRole]:
    with session_scope() as session:
        rows = list(session.scalars(select(TargetRole).order_by(TargetRole.created_at)))
        session.expunge_all()
        return rows


def add(title: str, profile: Profile) -> TargetRole:
    """Add a role, or update the pack of one with the same title."""
    cleaned = " ".join(title.split())[:120]
    if not cleaned:
        raise StorageError("a target role needs a title")
    with session_scope() as session:
        existing = session.scalar(select(TargetRole).where(TargetRole.title == cleaned))
        if existing is not None:
            existing.profile = str(profile)
            session.flush()
            session.expunge(existing)
            return existing
        count = len(list(session.scalars(select(TargetRole.id))))
        if count >= MAX_ROLES:
            raise StorageError(f"at most {MAX_ROLES} target roles")
        role = TargetRole(id=uuid.uuid4().hex[:16], title=cleaned, profile=str(profile))
        session.add(role)
        session.flush()
        session.expunge(role)
        log.info("target role added", extra={"profile": str(profile)})
        return role


def general_titles() -> list[str]:
    """The account's roles outside every expert pack, as the person typed them.

    These are searched for by their own words (`jobs.sync.sync_role_titles`):
    a General role has no pack vocabulary to search with.
    """
    return [role.title for role in list_roles() if role.profile == str(Profile.GENERAL)]


def remove(role_id: str) -> bool:
    with session_scope() as session:
        role = session.get(TargetRole, role_id)
        if role is None:
            return False
        session.delete(role)
        return True


def tracks() -> list[Profile]:
    """The packs this account works in, in a stable order.

    Every pack one of its roles points to, and every pack it holds a CV for -
    a CV uploaded before roles existed still counts. General is listed only
    when a role or a CV actually uses it. With nothing chosen yet, the local
    owner gets the three original tracks; an account gets none, and the pages
    ask it to name a role first.
    """
    with session_scope() as session:
        chosen = set(session.scalars(select(TargetRole.profile)))
        chosen |= set(session.scalars(select(Resume.profile)))
    ordered = [profile for profile in Profile if str(profile) in chosen]
    if not ordered and current_owner() == LOCAL_OWNER:
        return list(ORIGINAL_TRACKS)
    return ordered
