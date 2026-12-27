"""Who is asking: verifying the Supabase sign-in token on every API request.

The browser signs in with Supabase directly and receives a short-lived access
token (a JWT). It sends that token with every request as
`Authorization: Bearer <token>`. This module checks it **locally**, without a
call to Supabase per request:

- **Signature** against the project's public keys, published at
  `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`. Public keys can verify a
  token but cannot make one, so nothing secret is needed on this server.
- **Issuer** must be this project, so a token from someone else's Supabase
  project - validly signed by *their* keys - is refused.
- **Audience** must be `authenticated`, which Supabase gives signed-in users
  and not the anonymous role.
- **Expiry** is enforced by the library; Supabase access tokens last an hour
  and the browser refreshes them.

The keys are fetched once and kept for an hour. A token signed with a key id
the cache does not know triggers one refetch - that is what a key rotation in
the dashboard looks like from here - and is refused if the key is still
unknown afterwards.

Every failure becomes the same `AuthenticationError` with the same message.
The reason is logged, never sent: "signature invalid" versus "expired" is
useful to an attacker and to nobody else.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
from fastapi import Request
from starlette.concurrency import run_in_threadpool

from career_copilot.core.config import get_settings
from career_copilot.core.errors import AuthenticationError, ConfigError
from career_copilot.core.logging import get_logger
from career_copilot.storage import allowance
from career_copilot.storage.owner import set_owner

__all__ = ["CurrentUser", "clear_key_cache", "current_user", "jwks_url", "verify_token"]

log = get_logger(__name__)

#: Asymmetric only. HS256 would need the project's shared JWT secret on this
#: server, and accepting it alongside public-key algorithms is the classic
#: "algorithm confusion" hole.
_ALGORITHMS = ["ES256", "RS256"]
_AUDIENCE = "authenticated"
_KEYS_TTL_SECONDS = 3600.0
_FETCH_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class CurrentUser:
    """The signed-in user a request belongs to."""

    id: str
    email: str | None = None


def jwks_url(supabase_url: str) -> str:
    return supabase_url.rstrip("/") + "/auth/v1/.well-known/jwks.json"


def _issuer(supabase_url: str) -> str:
    return supabase_url.rstrip("/") + "/auth/v1"


class _KeyCache:
    """The project's public signing keys, refreshed hourly or on an unknown key id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at = 0.0
        self._source = ""

    def clear(self) -> None:
        with self._lock:
            self._keys = {}
            self._fetched_at = 0.0
            self._source = ""

    def key_for(self, kid: str, url: str) -> jwt.PyJWK | None:
        with self._lock:
            stale = url != self._source or time.monotonic() - self._fetched_at > _KEYS_TTL_SECONDS
            if stale or kid not in self._keys:
                self._keys = _fetch_keys(url)
                self._fetched_at = time.monotonic()
                self._source = url
            return self._keys.get(kid)


def _fetch_keys(url: str) -> dict[str, jwt.PyJWK]:
    """Download the JWKS. Honours `CC_FORCE_IPV4`, like every other client here.

    Supabase sits behind Cloudflare and publishes IPv6 addresses - the same
    situation that cost the job sources a measured 63 seconds each on a
    machine without an IPv6 route (`docs/weaknesses.md`, W16).
    """
    transport = httpx.HTTPTransport(local_address="0.0.0.0" if get_settings().force_ipv4 else None)
    try:
        with httpx.Client(timeout=_FETCH_TIMEOUT_SECONDS, transport=transport) as client:
            response = client.get(url)
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AuthenticationError(f"could not fetch signing keys: {type(exc).__name__}") from exc

    keys: dict[str, jwt.PyJWK] = {}
    for entry in payload.get("keys", []):
        kid = entry.get("kid")
        if not kid or entry.get("alg") not in _ALGORITHMS:
            continue
        try:
            keys[kid] = jwt.PyJWK(entry)
        except jwt.PyJWTError:
            log.warning("skipped an unreadable signing key", extra={"kid": kid})
    if not keys:
        log.warning("the project publishes no ES256/RS256 signing keys", extra={"url": url})
    return keys


_CACHE = _KeyCache()


def verify_token(token: str) -> CurrentUser:
    """The user a valid access token belongs to. Raises `AuthenticationError`."""
    settings = get_settings()
    if not settings.supabase_url:
        raise ConfigError("CC_AUTH_REQUIRED is on but SUPABASE_URL is empty")

    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"malformed token: {type(exc).__name__}") from exc

    kid = header.get("kid")
    if header.get("alg") not in _ALGORITHMS or not kid:
        raise AuthenticationError(f"refused token algorithm {header.get('alg')!r}")

    key = _CACHE.key_for(str(kid), jwks_url(settings.supabase_url))
    if key is None:
        raise AuthenticationError(f"unknown signing key {kid!r}")

    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=_ALGORITHMS,
            audience=_AUDIENCE,
            issuer=_issuer(settings.supabase_url),
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"token rejected: {type(exc).__name__}") from exc

    email = claims.get("email")
    return CurrentUser(id=str(claims["sub"]), email=str(email) if email else None)


async def current_user(request: Request) -> CurrentUser:
    """FastAPI dependency: the signed-in user, or a 401.

    Attached to every router except the health check and the sign-in
    configuration. It also makes that user the owner of every row the request
    reads or writes (`storage.owner`) - which is why it is `async`: FastAPI
    runs a plain function dependency in a worker thread, and an owner set
    there would vanish with the thread. Set here, in the request's own
    context, it reaches the route and every thread the route starts. The
    token check itself does blocking network I/O on a key-cache miss, so that
    part does run in a thread.
    """
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError("no bearer token on the request")
    user = await run_in_threadpool(verify_token, token.strip())
    set_owner(user.id)
    # The operator works on her own service without a daily allowance
    # (`storage.allowance.set_unlimited`); everyone else has one.
    if user.email and user.email.strip().lower() in get_settings().operators:
        allowance.set_unlimited()
    request.state.user = user
    return user


def clear_key_cache() -> None:
    """Forget the fetched keys. For tests, and for nothing else."""
    _CACHE.clear()
