# Phase 4.1 — Workspace-aware connector credential foundation

Date: 17 December 2026

## What this milestone adds

This milestone creates the first secure credential lifecycle layer for workspace-owned provider connections.

- EncryptedFileSecretStore stores provider secrets outside PostgreSQL using AES-256-GCM authenticated encryption.
- PostgreSQL integration_connections.credential_ref stores only an opaque reference. Access tokens, refresh tokens, API keys and passwords are not written to connection JSON fields.
- A new credential API stores, rotates and revokes connection credentials. The API never returns secret values.
- Every credential operation requires an active workspace membership and the owner/admin role.
- Credential rotation creates a new reference, commits that reference, then removes the previous secret.
- Revocation removes the database reference, disables synchronization and deletes the encrypted secret.
- resolve_connection_credentials checks the caller's active membership and verifies that the connection belongs to the same workspace before resolving a secret.
- integration_credential_audit records metadata-only events (stored, rotated, revoked). It contains no credential values.
- Alembic revision 20261217_0003 adds the credential lifecycle audit table without dropping existing data.

## API

All routes require a valid externally issued Bearer JWT.

| Method | Endpoint | Purpose |
|---|---|---|
| PUT | /api/v1/workspaces/{workspace_id}/connections/{connection_id}/credentials | Store or rotate credentials |
| DELETE | /api/v1/workspaces/{workspace_id}/connections/{connection_id}/credentials | Revoke stored credentials and disable sync |

PUT request shape:

    {
      "credentials": {
        "client_id": "provider-client-id",
        "client_secret": "provider-client-secret",
        "refresh_token": "provider-refresh-token"
      }
    }

The values above are examples only. Use the credential fields required by the particular connector. The request body is accepted only by this dedicated encrypted endpoint; ConnectionCreate.configuration continues to reject secret-like keys.

A successful PUT returns connection status, credential_configured, credential_verified=false and sync_enabled=false. It does not echo any credential field or value.

## Local encrypted-file setup

Credential storage is disabled by default. To enable the local/self-hosted encrypted-file backend, add these settings to the existing user-level SyncCore environment file:

    SECRET_STORE_BACKEND=encrypted_file
    SECRET_ENCRYPTION_KEY=<base64-encoded-32-byte-random-key>

The default environment file is %USERPROFILE%\.nexafab-synccore\.env. The default encrypted-secret directory is %USERPROFILE%\.nexafab-synccore\secrets; override it with SECRET_STORE_DIRECTORY where needed.

Generate a key locally without printing it to the terminal or committing it:

    python -c "import base64,secrets,pathlib; p=pathlib.Path.home()/'.nexafab-synccore'; p.mkdir(parents=True,exist_ok=True); f=p/'.env'; key=base64.b64encode(secrets.token_bytes(32)).decode(); old=f.read_text() if f.exists() else ''; lines=[x for x in old.splitlines() if not x.startswith(('SECRET_STORE_BACKEND=','SECRET_ENCRYPTION_KEY='))]; lines += ['SECRET_STORE_BACKEND=encrypted_file','SECRET_ENCRYPTION_KEY='+key]; f.write_text('\\n'.join(lines)+'\\n'); print('Secret-store settings written; key value was not displayed.')"

Keep this environment file and the secret directory outside Git. Restrict filesystem access to the SyncCore service account. Back up the encryption key separately and securely: losing the key makes the stored secrets unrecoverable. For production, inject the key from a managed key service and use a protected persistent volume. The current implementation does not yet include HashiCorp Vault or AWS Secrets Manager adapters.

## Important operational boundaries

- Encrypted storage is implemented, but provider-specific OAuth authorization, token refresh, live connection verification and automatic credential rotation are not implemented in this milestone.
- Current source provider, destination provider and partial inventory connector connector clients still use their existing application-level configuration. They have not yet been refactored to obtain credentials from each workspace's IntegrationConnection.credential_ref.
- The credential resolver is implemented and tested as the boundary that connector adapters must call in the next integration milestone.
- sync_enabled remains false. Storing credentials does not establish that a provider connection is valid and does not trigger synchronization.
- A successful test against the local encrypted-file backend does not certify the deployment filesystem, key management or production PostgreSQL configuration.

## Verification scope

Automated tests cover AES-GCM encryption/decryption, wrong-key authentication failure, deletion, key-format validation, workspace isolation, owner/admin authorization, secret non-disclosure, rotation, revocation and credential audit metadata. The migration test uses a temporary SQLite database. Live customer provider credentials and production PostgreSQL were not used.