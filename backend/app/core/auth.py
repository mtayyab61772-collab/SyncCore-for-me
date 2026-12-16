[Reading 73 lines from start (total: 73 lines, 0 remaining)]

"""Fail-closed verification for externally issued SyncCore access tokens."""
import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.config import get_settings

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedIdentity:
    subject: str
    issuer: str


def _decode_segment(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def verify_access_token(token: str, *, secret: str, issuer: str, audience: str, now: int | None = None) -> AuthenticatedIdentity:
    """Verify a compact HS256 JWT and return trusted identity claims."""
    try:
        header_part, payload_part, signature_part = token.split(".")
        header: dict[str, Any] = json.loads(_decode_segment(header_part))
        claims: dict[str, Any] = json.loads(_decode_segment(payload_part))
        supplied_signature = _decode_segment(signature_part)
    except Exception:
        raise ValueError("Malformed access token.") from None

    if header.get("alg") != "HS256" or header.get("typ", "JWT") != "JWT":
        raise ValueError("Unsupported access token algorithm.")
    signing_input = f"{header_part}.{payload_part}".encode("ascii")
    expected = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, supplied_signature):
        raise ValueError("Invalid access token signature.")

    current_time = int(time.time()) if now is None else now
    if claims.get("iss") != issuer:
        raise ValueError("Invalid access token issuer.")
    token_audience = claims.get("aud")
    if audience not in (token_audience if isinstance(token_audience, list) else [token_audience]):
        raise ValueError("Invalid access token audience.")
    if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        raise ValueError("Access token subject is missing.")
    if not isinstance(claims.get("exp"), (int, float)) or current_time >= claims["exp"]:
        raise ValueError("Access token is expired or has no expiry.")
    if "nbf" in claims and (not isinstance(claims["nbf"], (int, float)) or current_time < claims["nbf"]):
        raise ValueError("Access token is not active yet.")
    return AuthenticatedIdentity(subject=claims["sub"], issuer=issuer)


async def get_current_identity(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AuthenticatedIdentity:
    settings = get_settings()
    if not settings.auth_jwt_secret or len(settings.auth_jwt_secret.encode("utf-8")) < 32:
        raise HTTPException(status_code=503, detail="Workspace APIs are disabled until a 32-character AUTH_JWT_SECRET is configured.")
    if not settings.auth_jwt_issuer or not settings.auth_jwt_audience:
        raise HTTPException(status_code=503, detail="Workspace authentication issuer and audience are not configured.")
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="A valid Bearer access token is required.")
    try:
        return verify_access_token(credentials.credentials, secret=settings.auth_jwt_secret,
            issuer=settings.auth_jwt_issuer, audience=settings.auth_jwt_audience)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
