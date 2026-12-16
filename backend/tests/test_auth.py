[Reading 55 lines from start (total: 55 lines, 0 remaining)]

import base64
import hashlib
import hmac
import json
import pytest

from app.core.auth import verify_access_token


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _token(claims: dict, secret: str, header: dict | None = None) -> str:
    head = _b64(json.dumps(header or {"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    message = f"{head}.{body}".encode()
    signature = _b64(hmac.new(secret.encode(), message, hashlib.sha256).digest())
    return f"{head}.{body}.{signature}"


def test_valid_external_access_token_returns_identity():
    secret = "test-secret-that-is-at-least-32-bytes-long"
    token = _token({"iss": "https://identity.example", "aud": "synccore-api", "sub": "user-42", "exp": 2000}, secret)
    identity = verify_access_token(token, secret=secret, issuer="https://identity.example", audience="synccore-api", now=1000)
    assert identity.subject == "user-42"
    assert identity.issuer == "https://identity.example"


@pytest.mark.parametrize("claims", [
    {"iss": "wrong", "aud": "synccore-api", "sub": "u", "exp": 2000},
    {"iss": "https://identity.example", "aud": "wrong", "sub": "u", "exp": 2000},
    {"iss": "https://identity.example", "aud": "synccore-api", "sub": "u", "exp": 999},
    {"iss": "https://identity.example", "aud": "synccore-api", "exp": 2000},
])
def test_invalid_claims_are_rejected(claims):
    secret = "test-secret-that-is-at-least-32-bytes-long"
    token = _token(claims, secret)
    with pytest.raises(ValueError):
        verify_access_token(token, secret=secret, issuer="https://identity.example", audience="synccore-api", now=1000)


def test_non_hs256_algorithm_is_rejected():
    secret = "test-secret-that-is-at-least-32-bytes-long"
    token = _token({"iss": "https://identity.example", "aud": "synccore-api", "sub": "u", "exp": 2000}, secret, {"alg": "none", "typ": "JWT"})
    with pytest.raises(ValueError):
        verify_access_token(token, secret=secret, issuer="https://identity.example", audience="synccore-api", now=1000)


def test_signature_tampering_is_rejected():
    secret = "test-secret-that-is-at-least-32-bytes-long"
    token = _token({"iss": "https://identity.example", "aud": "synccore-api", "sub": "u", "exp": 2000}, secret)
    with pytest.raises(ValueError):
        verify_access_token(token[:-1] + ("A" if token[-1] != "A" else "B"),
            secret=secret, issuer="https://identity.example", audience="synccore-api", now=1000)
