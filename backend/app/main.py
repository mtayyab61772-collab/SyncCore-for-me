from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from app.core.errors import install_safe_validation_error_handler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import close_db, engine, get_db_session, init_db
from app.services.provider_entity_capabilities import (
    destination_write_capability,
    supports_sync_read,
)
from app.connectors.zoho_inventory import ZohoInventoryAPIError, ZohoInventoryConnector
from app.core.connector_registry import get_connector_registry
from app.api.workspaces import router as workspace_router
from app.api.semantic_mapping import router as semantic_mapping_router
from app.api.sync_orchestration import router as sync_orchestration_router
from app.api.destination_payloads import router as destination_payloads_router
from app.api.sync_safety import router as sync_safety_router
from app.api.sync_authorizations import router as sync_authorizations_router
from app.api.sync_execution import router as sync_execution_router
from app.api.event_sync import router as event_sync_router
from app.api.universal_mapping import router as universal_mapping_router
from app.api.universal_destination_payloads import router as universal_destination_payloads_router
from app.api.woocommerce_webhooks import router as woocommerce_webhook_router
from app.api.hubspot_webhooks import router as hubspot_webhook_router
from app.api.universal_sync_safety import router as universal_sync_safety_router

settings = get_settings()
zoho = ZohoInventoryConnector(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.auto_create_db_tables and engine is not None:
        await init_db()
    try:
        yield
    finally:
        await close_db()


app = FastAPI(
    title="NEXAFAB SyncCore API",
    version="0.2.0",
    description="Vendor-neutral business-system integration middleware with workspace-aware connectors, deterministic data mapping, event processing, guarded synchronization and audit workflows. Provider support depends on installed and verified adapters.",
    lifespan=lifespan,
)
install_safe_validation_error_handler(app)

from app.api.events import router as event_processing_router

app.include_router(event_processing_router)
app.include_router(workspace_router)
app.include_router(semantic_mapping_router)
app.include_router(sync_orchestration_router)
app.include_router(destination_payloads_router)
app.include_router(sync_safety_router)
app.include_router(sync_authorizations_router)
app.include_router(sync_execution_router)
app.include_router(event_sync_router)
app.include_router(universal_mapping_router)
app.include_router(universal_destination_payloads_router)
app.include_router(woocommerce_webhook_router)
app.include_router(hubspot_webhook_router)
app.include_router(universal_sync_safety_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-SyncCore-Write-Token"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "nexafab-synccore-api"}


@app.get("/api/v1/write-readiness")
async def write_readiness() -> dict[str, Any]:
    """Expose provider/entity write gates without revealing credentials or tenant data."""
    pairs = (
        ("woocommerce", "product"),
        ("woocommerce", "sales_order"),
        ("erpnext", "product"),
        ("erpnext", "sales_order"),
        ("hubspot", "contact"),
        ("salesforce", "contact"),
    )
    items: list[dict[str, Any]] = []
    for provider, entity_type in pairs:
        capability = destination_write_capability(provider, entity_type)
        items.append({
            "provider": provider,
            "entity_type": entity_type,
            "read_supported": supports_sync_read(provider, entity_type),
            "write_admitted": capability.admitted,
            "gates": {
                "adapter_available": capability.adapter_available,
                "schema_verified": capability.schema_verified,
                "tenant_qualified": capability.tenant_qualified,
                "atomic_concurrency_verified": capability.concurrency_guard_verified,
                "execution_enabled": capability.execution_enabled,
            },
            "block_reason": capability.block_reason,
            "policy_version": capability.policy_version,
            "policy_hash": capability.policy_hash,
        })
    return {
        "items": items,
        "write_admitted_count": sum(1 for item in items if item["write_admitted"]),
        "notice": "Read support is independent of write admission. All write gates must pass before execution is permitted.",
    }


@app.get("/api/v1/integrations")
async def list_integrations() -> dict[str, list[dict[str, Any]]]:
    configured = settings.zoho_is_configured
    connected = False
    if configured:
        try:
            await zoho.get_resource("warehouses")
            connected = True
        except ZohoInventoryAPIError:
            connected = False
    return {"items": [{
        "key": "zoho_inventory",
        "name": "Zoho Inventory",
        "api": "Inventory REST API",
        "configured": configured,
        "connected": connected,
    }]}


@app.get("/api/v1/connector-catalog")
async def connector_catalog(category: str | None = Query(default=None)) -> dict[str, Any]:
    """List provider connector capabilities and implementation readiness.

    Planned providers are explicitly labelled and are not advertised as
    operational integrations.
    """
    registry = get_connector_registry()
    items = [item.to_dict() for item in registry.list(category=category)]
    if not settings.generic_rest_allowed_hosts_csv.strip():
        for item in items:
            if item.get("provider") == "generic_rest":
                item["implementation_status"] = "disabled"
                item["multi_account_ready"] = False
                item["notes"] = (
                    "Generic REST runtime is implemented but disabled until an operator "
                    "sets SYNCCORE_GENERIC_REST_ALLOWED_HOSTS to exact approved API hostnames."
                )
    return {
        "items": items,
        "count": len(items),
        "notice": (
            "Catalog status describes the current codebase. A planned or partial "
            "connector is not a production-ready integration; multi-account "
            "support is not enabled until the adapter uses a workspace connection."
        ),
    }


@app.get("/api/v1/zoho/connection")
async def zoho_connection() -> dict[str, Any]:
    if not settings.zoho_is_configured:
        return {"configured": False, "connected": False, "message": "Zoho Inventory credentials are not configured."}
    try:
        payload = await zoho.get_resource("warehouses")
        return {
            "configured": True,
            "connected": True,
            "verified": True,
            "resource": "warehouses",
            "record_count": len(payload.get("warehouses", [])),
        }
    except ZohoInventoryAPIError as exc:
        return {"configured": True, "connected": False, "message": str(exc)}


@app.get("/api/v1/sync/runs")
async def list_sync_runs(
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = (await session.scalars(
        select(SyncRun).order_by(SyncRun.created_at.desc()).limit(limit)
    )).all()
    return {
        "items": [
            {
                "id": str(row.id),
                "source_provider": row.source_provider,
                "target_provider": row.target_provider,
                "entity_type": row.entity_type,
                "mode": row.mode,
                "status": row.status,
                "total_records": row.total_records,
                "succeeded_records": row.succeeded_records,
                "failed_records": row.failed_records,
                "created_at": row.created_at,
            }
            for row in rows
        ]
    }


@app.get("/api/v1/sync/runs/{run_id}/events")
async def get_sync_run_events(
    run_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    from uuid import UUID
    try:
        parsed_id = UUID(run_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid synchronization run ID.") from None
    run = await session.scalar(select(SyncRun).where(SyncRun.id == parsed_id))
    if not run:
        raise HTTPException(status_code=404, detail="Synchronization run was not found.")
    events = await session.scalars(
        select(SyncEvent)
        .where(SyncEvent.run_id == parsed_id)
        .order_by(SyncEvent.created_at.asc())
    )
    return {
        "items": [
            {
                "id": str(event.id),
                "severity": event.severity,
                "entity_type": event.entity_type,
                "source_record_id": event.source_record_id,
                "target_record_id": event.target_record_id,
                "event_code": event.event_code,
                "message": event.message,
                "details": event.details,
                "created_at": event.created_at,
            }
            for event in events
        ]
    }