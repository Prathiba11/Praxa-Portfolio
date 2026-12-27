"""The sign-in configuration the browser starts from.

Public, like the health check: the page asks for it before anyone has signed
in, because it is what tells the page how to sign someone in.
"""

from __future__ import annotations

from fastapi import APIRouter

from career_copilot.api.schemas import AuthConfigResponse
from career_copilot.core.config import get_settings

__all__ = ["router"]

router = APIRouter(tags=["auth"], prefix="/auth")


@router.get("/config", response_model=AuthConfigResponse)
def auth_config() -> AuthConfigResponse:
    settings = get_settings()
    return AuthConfigResponse(
        required=settings.auth_required,
        supabase_url=settings.supabase_url,
        publishable_key=settings.supabase_publishable_key,
    )
