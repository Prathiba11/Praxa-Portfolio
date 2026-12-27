"""Sign-in on the API: who gets in, who does not, and that nothing slips past.

Tokens here are real JWTs, signed with an elliptic-curve key generated for the
test - the same kind of key a Supabase project signs with. Only the download
of the public key set is replaced, so every check `verify_token` makes runs
for real: the signature, the algorithm, the issuer, the audience, the expiry.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from career_copilot.api import auth
from career_copilot.api.app import create_app
from career_copilot.core.config import get_settings
from career_copilot.core.errors import ConfigError

PROJECT = "https://proj.supabase.co"
ISSUER = f"{PROJECT}/auth/v1"
KID = "test-key-1"
PUBLIC_PATHS = {"/api/health", "/api/health/database", "/api/auth/config"}

_PRIVATE_KEY = ec.generate_private_key(ec.SECP256R1())
_OTHER_KEY = ec.generate_private_key(ec.SECP256R1())


def _jwk(private_key: ec.EllipticCurvePrivateKey, kid: str) -> dict[str, str]:
    public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private_key.public_key()))
    return {**public, "kid": kid, "alg": "ES256", "use": "sig"}


def _token(
    *,
    key: ec.EllipticCurvePrivateKey = _PRIVATE_KEY,
    kid: str = KID,
    sub: str = "user-123",
    email: str | None = "ada@example.com",
    issuer: str = ISSUER,
    audience: str = "authenticated",
    expires_in: int = 3600,
) -> str:
    now = int(time.time())
    claims: dict[str, object] = {
        "sub": sub,
        "aud": audience,
        "iss": issuer,
        "iat": now,
        "exp": now + expires_in,
        "role": "authenticated",
    }
    if email:
        claims["email"] = email
    return jwt.encode(claims, key, algorithm="ES256", headers={"kid": kid})


@pytest.fixture()
def fetches(monkeypatch) -> list[str]:
    """Every key-set download, recorded; the set holds the test key only."""
    calls: list[str] = []

    def fake_fetch(url: str) -> dict[str, jwt.PyJWK]:
        calls.append(url)
        return {KID: jwt.PyJWK(_jwk(_PRIVATE_KEY, KID))}

    monkeypatch.setattr(auth, "_fetch_keys", fake_fetch)
    return calls


@pytest.fixture()
def signed_in_app(api_settings, monkeypatch, fetches) -> Iterator[TestClient]:
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_test_0123456789abcdef")
    get_settings.cache_clear()
    auth.clear_key_cache()
    with TestClient(create_app()) as client:
        yield client
    auth.clear_key_cache()
    get_settings.cache_clear()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------- the open door


def test_the_health_check_needs_no_sign_in(signed_in_app):
    assert signed_in_app.get("/api/health").status_code == 200


def test_the_sign_in_configuration_is_public_and_complete(signed_in_app):
    response = signed_in_app.get("/api/auth/config")

    assert response.status_code == 200
    assert response.json() == {
        "required": True,
        "supabaseUrl": PROJECT,
        "publishableKey": "sb_publishable_test_0123456789abcdef",
    }


# ---------------------------------------------------------- who gets in


def test_a_valid_token_gets_in(signed_in_app):
    response = signed_in_app.get("/api/usage", headers=_bearer(_token()))
    assert response.status_code == 200


def test_the_token_says_who_the_user_is(fetches, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", PROJECT)
    get_settings.cache_clear()
    auth.clear_key_cache()

    user = auth.verify_token(_token(sub="abc-42", email="grace@example.com"))

    assert user == auth.CurrentUser(id="abc-42", email="grace@example.com")


def test_the_keys_are_fetched_once_not_per_request(signed_in_app, fetches):
    for _ in range(3):
        signed_in_app.get("/api/usage", headers=_bearer(_token()))
    assert fetches == [f"{PROJECT}/auth/v1/.well-known/jwks.json"]


# ---------------------------------------------------------- who does not


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer "},
        {"Authorization": f"Basic {_token()}"},
        {"Authorization": "Bearer not-a-jwt"},
    ],
    ids=["no header", "empty token", "wrong scheme", "not a jwt"],
)
def test_no_usable_token_is_a_401(signed_in_app, headers):
    response = signed_in_app.get("/api/usage", headers=headers)

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


@pytest.mark.parametrize(
    "token",
    [
        _token(expires_in=-60),
        _token(issuer="https://someone-else.supabase.co/auth/v1"),
        _token(audience="anon"),
        _token(key=_OTHER_KEY),
    ],
    ids=["expired", "another project", "anonymous role", "forged signature"],
)
def test_a_token_that_fails_any_check_is_a_401(signed_in_app, token):
    response = signed_in_app.get("/api/usage", headers=_bearer(token))
    assert response.status_code == 401


def test_every_refusal_reads_the_same(signed_in_app):
    """Which check failed is logged, not sent: the difference between
    "expired" and "bad signature" helps an attacker and nobody else."""
    bodies = {
        signed_in_app.get("/api/usage", headers=headers).json()["message"]
        for headers in ({}, _bearer(_token(expires_in=-60)), _bearer(_token(key=_OTHER_KEY)))
    }
    assert bodies == {"Please sign in to continue."}


def test_a_shared_secret_token_is_refused(signed_in_app):
    """Algorithm confusion: an HS256 token "signed" with something public must
    not be accepted just because the server holds a public key."""
    forged = jwt.encode(
        {"sub": "x", "aud": "authenticated", "iss": ISSUER, "exp": int(time.time()) + 60},
        "sb_publishable_test_0123456789abcdef",
        algorithm="HS256",
        headers={"kid": KID},
    )
    assert signed_in_app.get("/api/usage", headers=_bearer(forged)).status_code == 401


def test_an_unknown_key_id_refetches_once_then_refuses(signed_in_app, fetches):
    """A rotated key looks like an unknown key id. One refetch handles a real
    rotation; a second unknown id is a forgery, not a reason to keep fetching."""
    signed_in_app.get("/api/usage", headers=_bearer(_token()))
    response = signed_in_app.get("/api/usage", headers=_bearer(_token(kid="not-published")))

    assert response.status_code == 401
    assert len(fetches) == 2


def test_every_route_but_the_public_two_needs_a_sign_in(signed_in_app):
    """The property, rather than examples: walk every API route the app has
    and knock without a token. A router added later without protection fails
    here by name."""
    open_routes = []
    for route in signed_in_app.app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api"):
            continue
        if route.path in PUBLIC_PATHS:
            continue
        path = route.path.replace("{", "").replace("}", "")
        for method in route.methods:
            status = signed_in_app.request(method, path).status_code
            if status != 401:
                open_routes.append(f"{method} {route.path} -> {status}")

    assert not open_routes, f"reachable without signing in: {open_routes}"


# ---------------------------------------------------------- configuration


def test_auth_on_without_a_project_refuses_to_start(api_settings, monkeypatch):
    """Fail closed: a deployment that forgot SUPABASE_URL must not come up
    serving every route to anyone."""
    monkeypatch.setenv("CC_AUTH_REQUIRED", "true")
    monkeypatch.setenv("SUPABASE_URL", "")
    get_settings.cache_clear()

    with pytest.raises(ConfigError, match="SUPABASE_URL"):
        create_app()


def test_auth_off_opens_the_routes(client):
    """The local-development switch does what it says - and is the reason the
    default is on."""
    assert client.get("/api/usage").status_code == 200


# ------------------------------------------------- each user sees their own data


def test_signed_in_users_never_see_each_others_data(signed_in_app):
    """W25, end to end: the token decides whose rows a request reaches."""
    ada = _bearer(_token(sub="user-ada", email="ada@example.com"))
    grace = _bearer(_token(sub="user-grace", email="grace@example.com"))

    remembered = signed_in_app.post(
        "/api/memory", json={"text": "Only remote roles", "category": "other"}, headers=ada
    )
    assert remembered.status_code == 201
    pasted = signed_in_app.post(
        "/api/jobs/paste",
        json={
            "title": "DevOps Engineer",
            "company": "Bosch",
            "description": "Kubernetes and Terraform in Stuttgart.",
        },
        headers=ada,
    )
    assert pasted.status_code == 201
    job_id = pasted.json()["id"]

    assert signed_in_app.get("/api/memory", headers=grace).json() == []
    assert signed_in_app.get(f"/api/jobs/{job_id}", headers=grace).status_code == 404
    assert (
        signed_in_app.delete(f"/api/memory/{remembered.json()['id']}", headers=grace).status_code
        == 404
    )

    assert [fact["text"] for fact in signed_in_app.get("/api/memory", headers=ada).json()] == [
        "Only remote roles"
    ]
    assert signed_in_app.get(f"/api/jobs/{job_id}", headers=ada).status_code == 200
