"""Encrypted secret storage for workspace-scoped connector credentials.

The database stores only opaque references. The encrypted-file provider is a
self-hosted/local option; production deployments should protect its directory
and inject the encryption key from a dedicated KMS/secret manager.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Mapping, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class SecretStoreError(RuntimeError):
    """Base error for secret storage failures."""


class SecretNotFound(SecretStoreError):
    """Raised when a referenced secret does not exist."""


class SecretStore(Protocol):
    async def put(self, reference: str, values: Mapping[str, str]) -> None: ...
    async def get(self, reference: str) -> dict[str, str]: ...
    async def delete(self, reference: str) -> None: ...


def decode_encryption_key(encoded_key: str) -> bytes:
    """Decode a base64-encoded 256-bit AES key."""
    try:
        key = base64.b64decode(encoded_key.strip(), validate=True)
    except Exception:
        raise ValueError("SECRET_ENCRYPTION_KEY must be valid base64.") from None
    if len(key) != 32:
        raise ValueError("SECRET_ENCRYPTION_KEY must decode to exactly 32 bytes.")
    return key


class EncryptedFileSecretStore:
    """AES-256-GCM encrypted file store.

    Secret references are authenticated as AES-GCM associated data, and
    filenames are SHA-256 digests of references to prevent path traversal.
    Writes are atomic so readers never observe a partially written secret.
    """

    _MAGIC = b"SCG1"
    _NONCE_BYTES = 12

    def __init__(self, directory: str | Path, key: bytes):
        if len(key) != 32:
            raise ValueError("AES-256-GCM requires an exactly 32-byte key.")
        self.directory = Path(directory).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self._cipher = AESGCM(key)

    @staticmethod
    def _validate_reference(reference: str) -> str:
        if not isinstance(reference, str) or not reference or len(reference) > 512:
            raise ValueError("A non-empty secret reference of at most 512 characters is required.")
        if any(ord(character) < 32 for character in reference):
            raise ValueError("Secret references cannot contain control characters.")
        return reference

    def _path_for(self, reference: str) -> Path:
        reference = self._validate_reference(reference)
        filename = hashlib.sha256(reference.encode("utf-8")).hexdigest() + ".secret"
        return self.directory / filename

    @staticmethod
    def _validate_values(values: Mapping[str, str]) -> dict[str, str]:
        if not isinstance(values, Mapping) or not values:
            raise ValueError("At least one credential value is required.")
        result: dict[str, str] = {}
        for key, value in values.items():
            if not isinstance(key, str) or not key or len(key) > 64:
                raise ValueError("Credential field names must be 1–64 characters.")
            if not isinstance(value, str) or not value:
                raise ValueError("Credential values must be non-empty strings.")
            result[key] = value
        return result

    async def put(self, reference: str, values: Mapping[str, str]) -> None:
        reference = self._validate_reference(reference)
        payload = self._validate_values(values)
        await asyncio.to_thread(self._put_sync, reference, payload)

    def _put_sync(self, reference: str, values: dict[str, str]) -> None:
        nonce = os.urandom(self._NONCE_BYTES)
        plaintext = json.dumps(values, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ciphertext = self._cipher.encrypt(nonce, plaintext, reference.encode("utf-8"))
        envelope = self._MAGIC + nonce + ciphertext
        destination = self._path_for(reference)
        file_descriptor, temporary_name = tempfile.mkstemp(prefix=".synccore-", dir=self.directory)
        try:
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(envelope)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(temporary_name, 0o600)
            except OSError:
                # Windows ACLs are managed by the operator; encryption still protects contents.
                pass
            os.replace(temporary_name, destination)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)

    async def get(self, reference: str) -> dict[str, str]:
        reference = self._validate_reference(reference)
        return await asyncio.to_thread(self._get_sync, reference)

    def _get_sync(self, reference: str) -> dict[str, str]:
        path = self._path_for(reference)
        try:
            envelope = path.read_bytes()
        except FileNotFoundError:
            raise SecretNotFound("The referenced credential is not available.") from None
        minimum_length = len(self._MAGIC) + self._NONCE_BYTES + 16
        if len(envelope) < minimum_length or not envelope.startswith(self._MAGIC):
            raise SecretStoreError("Stored credential envelope is invalid.")
        nonce_start = len(self._MAGIC)
        nonce = envelope[nonce_start:nonce_start + self._NONCE_BYTES]
        ciphertext = envelope[nonce_start + self._NONCE_BYTES:]
        try:
            plaintext = self._cipher.decrypt(nonce, ciphertext, reference.encode("utf-8"))
            payload = json.loads(plaintext.decode("utf-8"))
        except (InvalidTag, UnicodeDecodeError, json.JSONDecodeError):
            raise SecretStoreError("Stored credential could not be authenticated or decrypted.") from None
        if not isinstance(payload, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in payload.items()
        ):
            raise SecretStoreError("Stored credential payload has an invalid shape.")
        return payload

    async def delete(self, reference: str) -> None:
        reference = self._validate_reference(reference)
        await asyncio.to_thread(self._delete_sync, reference)

    def _delete_sync(self, reference: str) -> None:
        try:
            self._path_for(reference).unlink()
        except FileNotFoundError:
            return


class InMemorySecretStore:
    """Test-only secret store; never selected by application configuration."""

    def __init__(self):
        self._values: dict[str, dict[str, str]] = {}

    async def put(self, reference: str, values: Mapping[str, str]) -> None:
        self._values[reference] = EncryptedFileSecretStore._validate_values(values).copy()

    async def get(self, reference: str) -> dict[str, str]:
        try:
            return self._values[reference].copy()
        except KeyError:
            raise SecretNotFound("The referenced credential is not available.") from None

    async def delete(self, reference: str) -> None:
        self._values.pop(reference, None)


def get_secret_store() -> SecretStore:
    """Build the explicitly configured secret-store backend or fail closed."""
    from app.config import get_settings

    settings = get_settings()
    if settings.secret_store_backend != "encrypted_file":
        raise SecretStoreError(
            "Connector credential storage is disabled. Configure SECRET_STORE_BACKEND=encrypted_file."
        )
    if not settings.secret_encryption_key:
        raise SecretStoreError(
            "Connector credential storage is disabled until SECRET_ENCRYPTION_KEY is configured."
        )
    try:
        key = decode_encryption_key(settings.secret_encryption_key)
        return EncryptedFileSecretStore(settings.secret_store_directory, key)
    except (OSError, ValueError) as exc:
        raise SecretStoreError(f"Connector secret store is not ready: {exc}") from None
