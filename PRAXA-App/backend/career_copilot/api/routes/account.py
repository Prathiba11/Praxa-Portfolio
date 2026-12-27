"""The signed-in account itself: who it is, its data to take away, and erasure.

`GET /account` tells the page who is signed in and whether they run the
service. `GET /account/export` downloads everything the account owns as one
JSON file (GDPR Art. 20). `DELETE /account` erases it all, sign-in included
(Art. 17) - asked for by name in the body, so a stray request cannot do it.

Nothing here spends money, and nothing here can reach another account's rows:
`storage.account` reads and deletes through the same owner filter and
row-level security as every other repository.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response

from career_copilot.api.operator import is_operator
from career_copilot.api.schemas import Camel
from career_copilot.core.config import get_settings
from career_copilot.core.logging import get_logger
from career_copilot.storage import account as account_store
from career_copilot.storage.db import init_db

__all__ = ["router"]

log = get_logger(__name__)

router = APIRouter(tags=["account"], prefix="/account")


class AccountOut(Camel):
    #: None with sign-in off: there is no account, only the local user.
    email: str | None
    operator: bool
    sign_in_required: bool


class EraseRequest(Camel):
    #: The word the person typed. Required, so erasure is never a side effect
    #: of a request sent for some other reason.
    confirm: Literal["DELETE"]


class EraseOut(Camel):
    rows_deleted: int
    sign_in_removed: bool


def _email(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    email = getattr(user, "email", None)
    return str(email) if email else None


@router.get("", response_model=AccountOut)
def who_am_i(request: Request) -> AccountOut:
    return AccountOut(
        email=_email(request),
        operator=is_operator(request),
        sign_in_required=get_settings().auth_required,
    )


@router.get("/export")
def export(request: Request) -> Response:
    """Everything the account owns, as one JSON file to download."""
    init_db()
    tables = account_store.export_current_account()
    body = {
        "exportedAt": datetime.now(UTC).isoformat(),
        "account": _email(request),
        "note": (
            "Everything PRAXA keeps for this account, one list per table. Search "
            "vectors are left out: they are numbers computed from the CV text, "
            "which is included."
        ),
        "tables": tables,
    }
    log.info("account exported", extra={"rows": sum(len(rows) for rows in tables.values())})
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    return Response(
        content=json.dumps(body, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="praxa-data-{stamp}.json"'},
    )


@router.delete("", response_model=EraseOut)
def erase(payload: EraseRequest) -> EraseOut:
    """Delete everything the account owns, then the sign-in. Cannot be undone."""
    init_db()
    erasure = account_store.erase_current_account()
    return EraseOut(
        rows_deleted=sum(erasure.rows.values()),
        sign_in_removed=erasure.sign_in_removed,
    )
