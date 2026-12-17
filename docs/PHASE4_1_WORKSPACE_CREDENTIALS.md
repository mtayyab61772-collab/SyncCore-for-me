# Phase 4.1 — Workspace-aware connector credential foundation

Date: 17 December 2026

## What this milestone adds

- EncryptedFileSecretStore stores provider secrets outside PostgreSQL using AES-256-GCM authenticated encryption.
- PostgreSQL integration_connections.credential_ref stores only an opaque reference. Access tokens, refresh tokens, API keys and passwords are not written to connection JSON fields.
- A new credential API stores, rotates and revokes connection credentials. The API never returns secret values.
- Every credential operation requires active workspace membership and the owner/admin role.
- Credential rotation creates a new reference, commits that reference, then removes the previous secret.
- Revocation removes the database reference, disables synchronization and deletes the encrypted secret.
- resolve_connection_credentials checks active membership and verifies that the connection belongs to the same workspace before resolving a secret.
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

The values are illustrative. Use only the credential fields required by the connector. ConnectionCreate.configuration continues to reject secret-like keys. Credential values are accepted only by this dedicated encrypted endpoint.

A successful PUT returns connection status, credential_configured, credential_verified=false and sync_enabled=false. It does not echo any credential field or value.

## Local encrypted-file setup

Credential storage is disabled by default. Add these settings to the user-level SyncCore environment file:

    SECRET_STORE_BACKEND=encrypted_file
    SECRET_ENCRYPTION_KEY=<base64-encoded-32-byte-random-key>

The default environment file is %USERPROFILE%\.nexafab-synccore\.env. The default encrypted-secret directory is %USERPROFILE%\.nexafab-synccore\secrets. Override it with SECRET_STORE_DIRECTORY when needed.

Generate a key locally without printing it or committing it:

    python -c "import base64,secrets,pathlib; p=pathlib.Path.home()/'.nexafab-synccore'; p.mkdir(parents=True,exist_ok=True); f=p/'.env'; key=base64.b64encode(secrets.token_bytes(32)).decode(); old=f.read_text() if f.exists() else ''; lines=[x for x in old.splitlines() if not x.startswith(('SECRET_STORE_BACKEND=','SECRET_ENCRYPTION_KEY='))]; lines += ['SECRET_STORE_BACKEND=encrypted_file','SECRET_ENCRYPTION_KEY='+key]; f.write_text('\\n'.join(lines)+'\\n'); print('Secret-store settings written; key value was not displayed.')"

Keep the environment file and secret directory outside Git. Restrict filesystem access to the SyncCore service account. Back up the encryption key separately and securely: losing the key makes stored secrets unrecoverable. For production, inject the key from a managed key service and use a protected persistent volume. HashiCorp Vault and AWS Secrets Manager adapters are not included yet.

## Important operational boundaries

- Provider-specific OAuth authorization, token refresh, live connection verification and automatic credential rotation are not implemented in this milestone.
- Current Shopify, SAP and Zoho connector clients still use their existing application-level configuration. They have not yet been refactored to obtain credentials from each workspace's IntegrationConnection.credential_ref.
- The credential resolver is implemented and tested as the boundary that connector adapters must call in the next integration milestone.
- sync_enabled remains false. Storing credentials does not establish that a provider connection is valid and does not trigger synchronization.
- Tests against the local encrypted-file backend do not certify deployment filesystem permissions, key management or production PostgreSQL.

## Verification scope

Automated tests cover AES-GCM encryption/decryption, wrong-key authentication failure, deletion, key-format validation, workspace isolation, owner/admin authorization, secret non-disclosure, rotation, revocation and credential audit metadata. The migration regression uses a temporary SQLite database. No live customer credentials or production database were used.
