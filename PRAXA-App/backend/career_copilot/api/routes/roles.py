"""Target roles: what the user is aiming for, in their own words.

    GET    /api/roles        the roles, the tracks they add up to, and every pack
    POST   /api/roles        add one; the pack is suggested from the title if not given
    DELETE /api/roles/{id}   remove one

A role is free text - "Werkstudent Data Analytics", "Senior Backend Engineer"
- and points at one expert pack, which decides the specialist notes, how
postings are sorted and what the interview asks about. A role no pack fits
points at `general`: the user's own CV and the career guides, which the page
says plainly instead of pretending to specialist depth.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import Field

from career_copilot.api.schemas import Camel, ProfileValue, profile_value
from career_copilot.core.packs import PACKS, pack
from career_copilot.core.types import Profile
from career_copilot.jobs.base import pack_for_title
from career_copilot.storage import roles as roles_repo
from career_copilot.storage.db import StorageError, init_db
from career_copilot.storage.models import TargetRole

__all__ = ["router"]

router = APIRouter(tags=["roles"], prefix="/roles")


class PackOut(Camel):
    profile: ProfileValue
    label: str
    tagline: str
    skills: list[str]
    #: False only for General, which has career guides but no specialist notes.
    specialist: bool


class RoleOut(Camel):
    id: str
    title: str
    profile: ProfileValue
    pack_label: str


class RolesOut(Camel):
    roles: list[RoleOut]
    #: The packs the pages offer this user, in a stable order.
    tracks: list[ProfileValue]
    packs: list[PackOut]
    max_roles: int


class RoleIn(Camel):
    title: str = Field(min_length=2, max_length=120)
    #: Leave empty to let the title decide.
    profile: ProfileValue | None = None


class SuggestionOut(Camel):
    profile: ProfileValue
    pack_label: str


def _role_out(role: TargetRole) -> RoleOut:
    profile = Profile(role.profile)
    return RoleOut(
        id=role.id, title=role.title, profile=profile_value(profile), pack_label=pack(profile).label
    )


@router.get("", response_model=RolesOut)
def list_roles() -> RolesOut:
    init_db()
    return RolesOut(
        roles=[_role_out(role) for role in roles_repo.list_roles()],
        tracks=[profile_value(profile) for profile in roles_repo.tracks()],
        packs=[
            PackOut(
                profile=profile_value(item.profile),
                label=item.label,
                tagline=item.tagline,
                skills=list(item.skills),
                specialist=item.profile is not Profile.GENERAL,
            )
            for item in PACKS
        ],
        max_roles=roles_repo.MAX_ROLES,
    )


@router.get("/suggest", response_model=SuggestionOut)
def suggest(title: str) -> SuggestionOut:
    """Which pack a title points to, for the form to pre-select as the user types."""
    profile = pack_for_title(title)
    return SuggestionOut(profile=profile_value(profile), pack_label=pack(profile).label)


@router.post("", response_model=RoleOut, status_code=201)
def add_role(payload: RoleIn) -> RoleOut:
    init_db()
    profile = Profile(payload.profile) if payload.profile else pack_for_title(payload.title)
    if len(roles_repo.list_roles()) >= roles_repo.MAX_ROLES and payload.title.strip() not in {
        role.title for role in roles_repo.list_roles()
    }:
        raise HTTPException(
            status_code=400,
            detail=f"You can keep up to {roles_repo.MAX_ROLES} target roles - remove one first.",
        )
    try:
        role = roles_repo.add(payload.title, profile)
    except StorageError as exc:
        raise HTTPException(status_code=400, detail="That role could not be saved.") from exc
    return _role_out(role)


@router.delete("/{role_id}", status_code=204)
def remove_role(role_id: str) -> None:
    init_db()
    if not roles_repo.remove(role_id):
        raise HTTPException(status_code=404, detail="No such role.")
