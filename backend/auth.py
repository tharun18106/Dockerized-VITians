"""OIDC access-token validation and role-based API dependencies."""

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable
from urllib.parse import urlparse

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient, PyJWKClientConnectionError


_bearer = HTTPBearer(auto_error=False)
_ALLOWED_ROLES = frozenset({"administrator", "operator", "viewer"})
_ROLE_HIERARCHY = {
    "administrator": frozenset({"administrator", "operator", "viewer"}),
    "operator": frozenset({"operator", "viewer"}),
    "viewer": frozenset({"viewer"}),
}


@dataclass(frozen=True)
class Principal:
    subject: str
    roles: frozenset[str]


@lru_cache(maxsize=4)
def _jwks_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300)


def _auth_configuration() -> tuple[str, str, str, str]:
    issuer = os.getenv("SENTINEL_OIDC_ISSUER", "").strip()
    audience = os.getenv("SENTINEL_OIDC_AUDIENCE", "")
    jwks_url = os.getenv("SENTINEL_OIDC_JWKS_URL", "")
    roles_claim = os.getenv("SENTINEL_OIDC_ROLES_CLAIM", "roles")
    if not issuer or not audience or not jwks_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OIDC authentication is not configured; protected API routes fail closed",
        )
    issuer_url = urlparse(issuer)
    jwks_parsed = urlparse(jwks_url)
    local_http_hosts = {"localhost", "127.0.0.1", "::1"}
    for parsed in (issuer_url, jwks_parsed):
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in local_http_hosts):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="OIDC issuer and JWKS URLs must use HTTPS outside localhost",
            )
    return issuer, audience, jwks_url, roles_claim


def authenticate_access_token(token: str) -> Principal:
    issuer, audience, jwks_url, roles_claim = _auth_configuration()
    try:
        signing_key = _jwks_client(jwks_url).get_signing_key_from_jwt(token).key
    except PyJWKClientConnectionError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OIDC signing keys are temporarily unavailable",
        ) from error
    except jwt.PyJWTError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            audience=audience,
            issuer=issuer,
            leeway=30,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except jwt.PyJWTError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error

    subject = claims.get("sub")
    issued_at = claims.get("iat")
    expires_at = claims.get("exp")
    if not isinstance(subject, str) or not subject.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token has no valid subject")
    try:
        max_lifetime = int(os.getenv("SENTINEL_OIDC_MAX_TOKEN_LIFETIME_SECONDS", "3600"))
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OIDC token lifetime policy is misconfigured",
        ) from error
    if (
        max_lifetime <= 0
        or not isinstance(issued_at, (int, float))
        or not isinstance(expires_at, (int, float))
        or expires_at <= issued_at
        or expires_at - issued_at > max_lifetime
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token lifetime exceeds policy")
    raw_roles = claims.get(roles_claim)
    if isinstance(raw_roles, str):
        raw_roles = [raw_roles]
    if not isinstance(raw_roles, list) or not all(isinstance(role, str) for role in raw_roles):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token has no valid role claim")
    roles = frozenset(raw_roles)
    if not roles.intersection(_ALLOWED_ROLES):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Token has no Sentinel role")
    return Principal(subject=subject, roles=roles)


@lru_cache(maxsize=3)
def require_roles(required_role: str) -> Callable[..., Principal]:
    if required_role not in _ROLE_HIERARCHY:
        raise ValueError(f"Unknown Sentinel role: {required_role}")

    def role_dependency(
        credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    ) -> Principal:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bearer access token required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        principal = authenticate_access_token(credentials.credentials)
        if not any(
            required_role in _ROLE_HIERARCHY.get(role, frozenset())
            for role in principal.roles
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return principal

    return role_dependency
