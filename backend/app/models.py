from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class IntegrationAccount(Base):
    __tablename__ = "integration_accounts"
    __table_args__ = (
        UniqueConstraint("provider", "external_account_id", name="uq_integration_provider_account"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(String(40), index=True)
    external_account_id: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ExternalRecordMapping(Base):
    __tablename__ = "external_record_mappings"
    __table_args__ = (
        UniqueConstraint(
            "provider", "entity_type", "external_id",
            name="uq_external_record_provider_entity_id",
        ),
        Index("ix_external_mapping_canonical", "entity_type", "canonical_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    provider: Mapped[str] = mapped_column(String(40), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    external_id: Mapped[str] = mapped_column(String(255))
    canonical_id: Mapped[str] = mapped_column(String(255), index=True)
    sku: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class IntegrationEvent(Base):
    __tablename__ = "integration_events"
    __table_args__ = (
        UniqueConstraint("event_key", name="uq_integration_event_key"),
        UniqueConstraint("idempotency_key", name="uq_integration_event_idempotency_key"),
        Index("ix_integration_event_status_received", "status", "received_at"),
        Index("ix_integration_event_workspace_connection", "workspace_id", "connection_id", "received_at"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    event_key: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    source: Mapped[str] = mapped_column(String(60), default="internal")
    entity_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    workspace_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True, index=True
    )
    connection_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    external_record_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    schema_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IntegrationEventOutbox(Base):
    """Transactional message outbox; committed with its IntegrationEvent row."""

    __tablename__ = "integration_event_outbox"
    __table_args__ = (
        UniqueConstraint("delivery_key", name="uq_event_outbox_delivery_key"),
        Index("ix_event_outbox_status_next_attempt", "status", "next_attempt_at"),
        Index("ix_event_outbox_event_key", "event_key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    delivery_key: Mapped[str] = mapped_column(String(64), default=lambda: str(uuid4()))
    event_key: Mapped[str] = mapped_column(String(255))
    event_kind: Mapped[str] = mapped_column(String(30))
    payload: Mapped[dict] = mapped_column(JSON)
    workspace_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True, index=True
    )
    connection_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    provider: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    entity_type: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    source_provider: Mapped[str] = mapped_column(String(40), index=True)
    target_provider: Mapped[str] = mapped_column(String(40), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    mode: Mapped[str] = mapped_column(String(20), default="dry_run")
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    total_records: Mapped[int] = mapped_column(Integer, default=0)
    succeeded_records: Mapped[int] = mapped_column(Integer, default=0)
    failed_records: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    events: Mapped[list["SyncEvent"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SyncEvent(Base):
    __tablename__ = "sync_events"
    __table_args__ = (
        Index("ix_sync_event_run_created", "run_id", "created_at"),
        Index("ix_sync_event_entity", "entity_type", "source_record_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sync_runs.id", ondelete="CASCADE"), index=True
    )
    severity: Mapped[str] = mapped_column(String(20), default="info")
    entity_type: Mapped[str] = mapped_column(String(40))
    source_record_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_record_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_code: Mapped[str] = mapped_column(String(80), index=True)
    message: Mapped[str] = mapped_column(String(500))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    run: Mapped[SyncRun] = relationship(back_populates="events")



class Workspace(Base):
    """A customer organization or agency workspace in SyncCore."""

    __tablename__ = "workspaces"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_workspace_slug"),
        Index("ix_workspace_status_created", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255))
    slug: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(30), default="active")
    settings_json: Mapped[dict] = mapped_column("settings", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class WorkspaceMember(Base):
    """Links an authenticated identity to a workspace and its role.

    external_user_id is the stable subject from the future authentication
    provider; it is not a password or authentication secret.
    """

    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "identity_provider", "external_user_id",
            name="uq_workspace_member_identity",
        ),
        Index("ix_workspace_member_user", "identity_provider", "external_user_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    identity_provider: Mapped[str] = mapped_column(String(80), default="pending_auth")
    external_user_id: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(30), default="member")
    status: Mapped[str] = mapped_column(String(30), default="invited")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class IntegrationConnection(Base):
    """One provider account connected to one SyncCore workspace.

    Store only a secret-manager reference in credential_ref. Never place
    access tokens, refresh tokens, API keys, or client secrets in JSON fields.
    """

    __tablename__ = "integration_connections"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "provider", "external_account_id",
            name="uq_workspace_provider_external_account",
        ),
        Index("ix_connection_workspace_status", "workspace_id", "status"),
        Index("ix_connection_provider_status", "provider", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(60), index=True)
    external_account_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    auth_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    credential_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    configuration_json: Mapped[dict] = mapped_column("configuration", JSON, default=dict)
    granted_scopes_json: Mapped[list] = mapped_column("granted_scopes", JSON, default=list)
    capabilities_json: Mapped[dict] = mapped_column("capabilities", JSON, default=dict)
    sync_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class SemanticConceptRecord(Base):
    """Persisted, versioned SyncCore semantic vocabulary definitions."""

    __tablename__ = "semantic_concepts"
    __table_args__ = (
        UniqueConstraint("concept_id", "schema_version", name="uq_semantic_concept_version"),
        Index("ix_semantic_concept_id", "concept_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    concept_id: Mapped[str] = mapped_column(String(160))
    target_path: Mapped[str] = mapped_column(String(255))
    label: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(String(1000))
    data_type: Mapped[str] = mapped_column(String(40))
    schema_version: Mapped[str] = mapped_column(String(40), default="1.0.0")
    unit: Mapped[str | None] = mapped_column(String(80), nullable=True)
    required: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SemanticSchemaSnapshot(Base):
    """A sanitized schema description discovered from a provider sample."""

    __tablename__ = "semantic_schema_snapshots"
    __table_args__ = (
        Index("ix_semantic_schema_workspace_provider", "workspace_id", "provider", "entity_type"),
        Index("ix_semantic_schema_hash", "schema_hash"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    integration_connection_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    provider: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="product")
    schema_version: Mapped[str] = mapped_column(String(64))
    schema_hash: Mapped[str] = mapped_column(String(64))
    field_count: Mapped[int] = mapped_column(Integer, default=0)
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    schema_json: Mapped[dict] = mapped_column("schema", JSON, default=dict)
    source_metadata_json: Mapped[dict] = mapped_column("source_metadata", JSON, default=dict)
    discovered_by: Mapped[str] = mapped_column(String(255))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SemanticMappingRuleRecord(Base):
    """Workspace-scoped deterministic rule with explicit approval state."""

    __tablename__ = "semantic_mapping_rules"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "provider", "entity_type", "source_path", "version",
            name="uq_semantic_rule_workspace_source_version",
        ),
        Index("ix_semantic_rule_lookup", "workspace_id", "provider", "entity_type"),
        Index("ix_semantic_rule_concept", "workspace_id", "concept_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="product")
    source_path: Mapped[str] = mapped_column(String(255))
    concept_id: Mapped[str] = mapped_column(String(160), index=True)
    transforms_json: Mapped[list] = mapped_column("transforms", JSON, default=list)
    value_map_json: Mapped[dict | None] = mapped_column("value_map", JSON, nullable=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    approval_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(String(1000), default="")
    created_by: Mapped[str] = mapped_column(String(255))
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class SemanticMappingApprovalAudit(Base):
    """Append-only approval/rejection history for workspace mapping rules."""

    __tablename__ = "semantic_mapping_approval_audit"
    __table_args__ = (
        Index("ix_semantic_approval_rule_created", "mapping_rule_id", "created_at"),
        Index("ix_semantic_approval_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    mapping_rule_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("semantic_mapping_rules.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(30))
    previous_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    new_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(1000), default="")
    actor_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class IntegrationCredentialAudit(Base):
    """Metadata-only audit trail for credential lifecycle operations."""

    __tablename__ = "integration_credential_audit"
    __table_args__ = (
        Index("ix_credential_audit_workspace_created", "workspace_id", "created_at"),
        Index("ix_credential_audit_connection_created", "connection_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    connection_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    provider: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(30))
    actor_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceSyncRun(Base):
    """Workspace-scoped orchestration plan and synchronization run ledger.

    Phase 5 initially persists preview-only plans. The model deliberately
    separates workspace runs from legacy global SyncRun history.
    """

    __tablename__ = "workspace_sync_runs"
    __table_args__ = (
        Index("ix_workspace_sync_run_status_created", "workspace_id", "status", "created_at"),
        Index("ix_workspace_sync_run_connections", "source_connection_id", "target_connection_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    source_connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="RESTRICT"), index=True
    )
    target_connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="RESTRICT"), index=True
    )
    source_provider: Mapped[str] = mapped_column(String(60), index=True)
    target_provider: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="product")
    mode: Mapped[str] = mapped_column(String(24), default="preview_only")
    status: Mapped[str] = mapped_column(String(30), default="planning", index=True)
    policy_version: Mapped[str] = mapped_column(String(40), default="product-sync-plan-v1")
    correlation_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    requested_by: Mapped[str] = mapped_column(String(255))
    source_records: Mapped[int] = mapped_column(Integer, default=0)
    target_records: Mapped[int] = mapped_column(Integer, default=0)
    source_ready_records: Mapped[int] = mapped_column(Integer, default=0)
    target_ready_records: Mapped[int] = mapped_column(Integer, default=0)
    exact_sku_matches: Mapped[int] = mapped_column(Integer, default=0)
    records_needing_review: Mapped[int] = mapped_column(Integer, default=0)
    summary_json: Mapped[dict] = mapped_column("summary", JSON, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceSyncEvent(Base):
    """Tenant-scoped metadata audit event emitted by the sync orchestrator."""

    __tablename__ = "workspace_sync_events"
    __table_args__ = (
        Index("ix_workspace_sync_event_run_created", "run_id", "created_at"),
        Index("ix_workspace_sync_event_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="CASCADE"), index=True
    )
    severity: Mapped[str] = mapped_column(String(20), default="info")
    event_code: Mapped[str] = mapped_column(String(80), index=True)
    message: Mapped[str] = mapped_column(String(500))
    source_record_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_record_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    details_json: Mapped[dict] = mapped_column("details", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class DestinationMappingRule(Base):
    """Explicit workspace-approved canonical-to-destination field mapping."""

    __tablename__ = "destination_mapping_rules"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "provider", "entity_type", "target_path", "version",
            name="uq_destination_rule_workspace_target_version",
        ),
        Index("ix_destination_rule_workspace_provider", "workspace_id", "provider", "entity_type"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="product")
    canonical_path: Mapped[str] = mapped_column(String(255))
    target_path: Mapped[str] = mapped_column(String(255))
    transforms_json: Mapped[list] = mapped_column("transforms", JSON, default=list)
    value_map_json: Mapped[dict | None] = mapped_column("value_map", JSON, nullable=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    approval_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(String(1000), default="")
    created_by: Mapped[str] = mapped_column(String(255))
    approved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class DestinationMappingRuleAudit(Base):
    """Append-only audit trail for destination mapping rule approvals."""

    __tablename__ = "destination_mapping_rule_audit"
    __table_args__ = (
        Index("ix_destination_rule_audit_rule_created", "mapping_rule_id", "created_at"),
        Index("ix_destination_rule_audit_workspace_created", "workspace_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    mapping_rule_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("destination_mapping_rules.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(30))
    previous_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    new_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(1000), default="")
    actor_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceSyncPayloadPreview(Base):
    """Workspace-scoped destination payload staging preview; never executable."""

    __tablename__ = "workspace_sync_payload_previews"
    __table_args__ = (
        Index("ix_payload_preview_run_created", "run_id", "created_at"),
        Index("ix_payload_preview_workspace_provider", "workspace_id", "target_provider", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="CASCADE"), index=True
    )
    target_provider: Mapped[str] = mapped_column(String(60), index=True)
    contract_id: Mapped[str] = mapped_column(String(100))
    preview_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0)
    ready_count: Mapped[int] = mapped_column(Integer, default=0)
    preview_json: Mapped[dict] = mapped_column("preview", JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)



class WorkspaceSyncOperation(Base):
    """Workspace-scoped idempotency ledger for non-executable sync candidates."""

    __tablename__ = "workspace_sync_operations"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "idempotency_key",
            name="uq_workspace_sync_operation_idempotency",
        ),
        Index("ix_workspace_sync_operation_logical", "workspace_id", "logical_operation_key"),
        Index("ix_workspace_sync_operation_run", "workspace_id", "run_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="CASCADE"), index=True
    )
    last_seen_run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="CASCADE"), index=True
    )
    preview_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_payload_previews.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    source_connection_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True))
    target_connection_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True))
    source_provider: Mapped[str] = mapped_column(String(60))
    target_provider: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(40), default="product")
    source_record_id: Mapped[str] = mapped_column(String(255), default="")
    target_record_id: Mapped[str] = mapped_column(String(255), default="")
    logical_operation_key: Mapped[str] = mapped_column(String(64), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    source_snapshot_hash: Mapped[str] = mapped_column(String(64))
    target_snapshot_hash: Mapped[str] = mapped_column(String(64))
    target_provider_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    mapping_profile_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(30), default="ready_for_review", index=True)
    conflict_codes_json: Mapped[list] = mapped_column("conflict_codes", JSON, default=list)
    seen_count: Mapped[int] = mapped_column(Integer, default=1)
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)



class WorkspaceSyncExecutionAuthorization(Base):
    """Two-person approval record bound to an immutable sync operation snapshot."""

    __tablename__ = "workspace_sync_execution_authorizations"
    __table_args__ = (
        Index(
            "ix_sync_execution_auth_operation_status",
            "workspace_id", "operation_id", "status",
        ),
        Index(
            "ix_sync_execution_auth_run_created",
            "workspace_id", "run_id", "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    operation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_operations.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="CASCADE"), index=True
    )
    target_connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="RESTRICT"), index=True
    )
    logical_operation_key: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(64))
    payload_hash: Mapped[str] = mapped_column(String(64))
    source_snapshot_hash: Mapped[str] = mapped_column(String(64))
    target_snapshot_hash: Mapped[str] = mapped_column(String(64))
    target_provider_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    target_schema_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    write_capability_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mapping_profile_hash: Mapped[str] = mapped_column(String(64))
    approval_policy_version: Mapped[str] = mapped_column(String(40), default="two-person-approval-v1")
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    requested_by: Mapped[str] = mapped_column(String(255))
    request_reason: Mapped[str] = mapped_column(String(1000))
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class WorkspaceSyncExecutionAuthorizationAudit(Base):
    """Append-only audit events for execution approval and revocation decisions."""

    __tablename__ = "workspace_sync_execution_authorization_audit"
    __table_args__ = (
        Index(
            "ix_sync_execution_auth_audit_workspace_created",
            "workspace_id", "created_at",
        ),
        Index(
            "ix_sync_execution_auth_audit_authorization_created",
            "authorization_id", "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    authorization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspace_sync_execution_authorizations.id", ondelete="CASCADE"),
        index=True,
    )
    action: Mapped[str] = mapped_column(String(30))
    actor_id: Mapped[str] = mapped_column(String(255))
    note: Mapped[str] = mapped_column(String(1000), default="")
    metadata_json: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceSyncExecutionTargetLock(Base):
    """Stable database row used as a transaction-scoped target-product mutex."""

    __tablename__ = "workspace_sync_execution_target_locks"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "target_connection_id", "target_record_id",
            name="uq_workspace_sync_target_lock",
        ),
        Index("ix_workspace_sync_target_lock_connection", "workspace_id", "target_connection_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    target_connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="CASCADE"), index=True
    )
    target_record_id: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceSyncExecutionAttempt(Base):
    """Idempotent execution-attempt ledger; Phase 5.5 is dry-run only."""

    __tablename__ = "workspace_sync_execution_attempts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "attempt_key", name="uq_workspace_execution_attempt_key"),
        Index("ix_execution_attempt_run_created", "workspace_id", "run_id", "created_at"),
        Index("ix_execution_attempt_operation_status", "workspace_id", "operation_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="CASCADE"), index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("workspace_sync_operations.id", ondelete="CASCADE"), index=True)
    authorization_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("workspace_sync_execution_authorizations.id", ondelete="RESTRICT"), index=True)
    attempt_key: Mapped[str] = mapped_column(String(64), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(20), default="dry_run")
    status: Mapped[str] = mapped_column(String(30), index=True)
    reason_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result_json: Mapped[dict] = mapped_column("result", JSON, default=dict)
    requested_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class WorkspaceEventSyncRoute(Base):
    """Explicit workspace route from a source connection to a preview-only target."""

    __tablename__ = "workspace_event_sync_routes"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "source_connection_id", "target_connection_id", "entity_type",
            name="uq_workspace_event_sync_route",
        ),
        Index("ix_event_sync_route_source_enabled", "workspace_id", "source_connection_id", "entity_type", "enabled"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    source_connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="CASCADE"), index=True
    )
    target_connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_connections.id", ondelete="CASCADE"), index=True
    )
    entity_type: Mapped[str] = mapped_column(String(40), default="product")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    mode: Mapped[str] = mapped_column(String(20), default="preview_only")
    created_by: Mapped[str] = mapped_column(String(255))
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class WorkspaceEventSyncTrigger(Base):
    """Idempotent durable preview trigger created from a normalized source event."""

    __tablename__ = "workspace_event_sync_triggers"
    __table_args__ = (
        UniqueConstraint(
            "integration_event_id", "route_id",
            name="uq_workspace_event_sync_trigger_event_route",
        ),
        Index("ix_event_sync_trigger_workspace_status", "workspace_id", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    integration_event_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("integration_events.id", ondelete="CASCADE"), index=True
    )
    route_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_event_sync_routes.id", ondelete="CASCADE"), index=True
    )
    sync_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspace_sync_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(30), default="queued_for_preview", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )


class UniversalDestinationPayloadPreview(Base):
    """Persistent workspace-scoped preview history; never an executable write request."""

    __tablename__ = "universal_destination_payload_previews"
    __table_args__ = (
        Index("ix_universal_preview_workspace_created", "workspace_id", "created_at"),
        Index(
            "ix_universal_preview_workspace_provider_entity",
            "workspace_id", "provider", "entity_type", "created_at",
        ),
        Index("ix_universal_preview_hash", "preview_hash"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(60), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), index=True)
    canonical_schema_version: Mapped[str] = mapped_column(String(40))
    target_contract_id: Mapped[str] = mapped_column(String(120))
    target_contract_version: Mapped[str] = mapped_column(String(40))
    target_schema_hash: Mapped[str] = mapped_column(String(64), index=True)
    preview_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(30), index=True)
    rule_count: Mapped[int] = mapped_column(Integer, default=0)
    applied_rule_count: Mapped[int] = mapped_column(Integer, default=0)
    preview_json: Mapped[dict] = mapped_column("preview", JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)