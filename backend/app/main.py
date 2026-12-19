import asyncio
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
from app.models import ShopifyWebhookEvent, SyncEvent, SyncRun
from app.services.canonical import build_shopify_product_preview
from app.connectors.shopify import ShopifyAPIError, ShopifyConnector
from app.connectors.sap_s4hana import SAPAPIError, SAPS4HANAConnector
from app.connectors.zoho_inventory import ZohoInventoryAPIError, ZohoInventoryConnector
from app.core.connector_registry import get_connector_registry
from app.api.workspaces import router as workspace_router
from app.api.semantic_mapping import router as semantic_mapping_router
from app.api.sync_orchestration import router as sync_orchestration_router
from app.api.destination_payloads import router as destination_payloads_router
from app.api.sync_safety import router as sync_safety_router
from app.api.sync_authorizations import router as sync_authorizations_router
from app.api.sync_execution import router as sync_execution_router

settings = get_settings()
shopify = ShopifyConnector(settings)
sap = SAPS4HANAConnector(settings)
zoho = ZohoInventoryConnector(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    if settings.auto_create_db_tables and engine is not None:
        await init_db()
    from app.services.shopify_webhooks import webhook_worker_loop
    worker_task = asyncio.create_task(webhook_worker_loop())
    try:
        yield
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
        shopify.clear_token_cache()
        await close_db()


app = FastAPI(
    title="NEXAFAB SyncCore API",
    version="0.2.0",
    description="SAP-focused business-system integration and synchronization API.",
    lifespan=lifespan,
)
install_safe_validation_error_handler(app)

from app.services.shopify_webhooks import router as shopify_webhook_router
from app.api.events import router as event_processing_router
from app.api.shopify_event_receiver import router as shopify_event_router

app.include_router(shopify_webhook_router)
app.include_router(event_processing_router)
app.include_router(shopify_event_router)
app.include_router(workspace_router)
app.include_router(semantic_mapping_router)
app.include_router(sync_orchestration_router)
app.include_router(destination_payloads_router)
app.include_router(sync_safety_router)
app.include_router(sync_authorizations_router)
app.include_router(sync_execution_router)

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


@app.get("/api/v1/integrations")
async def list_integrations() -> dict[str, list[dict[str, Any]]]:
    sap_status = await sap.get_status()
    return {
        "items": [
            {
                "key": "shopify",
                "name": "Shopify",
                "api": "Admin GraphQL API",
                "configured": settings.shopify_is_configured,
            },
            {
                "key": "sap_s4hana",
                "name": "SAP S/4HANA Cloud",
                "api": "OData V2 APIs (shared read-only sandbox)",
                "configured": settings.sap_is_configured,
                "connected": bool(sap_status.get("connected")),
                "writes_supported": False,
            },
            {
                "key": "zoho_inventory",
                "name": "Zoho Inventory",
                "api": "Inventory REST API",
                "configured": settings.zoho_is_configured,
            },
        ]
    }


@app.get("/api/v1/connector-catalog")
async def connector_catalog(category: str | None = Query(default=None)) -> dict[str, Any]:
    """List provider connector capabilities and implementation readiness.

    Planned providers are explicitly labelled and are not advertised as
    operational integrations.
    """
    registry = get_connector_registry()
    items = [item.to_dict() for item in registry.list(category=category)]
    return {
        "items": items,
        "count": len(items),
        "notice": (
            "Catalog status describes the current codebase. A planned or partial "
            "connector is not a production-ready integration; multi-account "
            "support is not enabled until the adapter uses a workspace connection."
        ),
    }


@app.get("/api/v1/shopify/status")
async def shopify_status() -> dict[str, Any]:
    if not settings.shopify_is_configured:
        return {
            "connected": False,
            "configured": False,
            "message": "Shopify credentials are not configured.",
            "shop": None,
            "granted_scopes": [],
        }
    try:
        result = await shopify.get_shop_and_scopes()
        return {
            "connected": True,
            "configured": True,
            "message": "Connected to Shopify Admin GraphQL API.",
            **result,
        }
    except ShopifyAPIError as exc:
        return {
            "connected": False,
            "configured": True,
            "message": str(exc),
            "shop": None,
            "granted_scopes": [],
        }


@app.get("/api/v1/shopify/products")
async def shopify_products(first: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    try:
        return await shopify.get_products(first=first)
    except ShopifyAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/v1/shopify/inventory")
async def shopify_inventory(first: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    try:
        return await shopify.get_inventory_levels(first=first)
    except ShopifyAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/v1/shopify/orders")
async def shopify_orders(first: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    try:
        return await shopify.get_recent_orders(first=first)
    except ShopifyAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/v1/webhooks/shopify/status")
async def shopify_webhook_status(
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    rows = (await session.scalars(
        select(ShopifyWebhookEvent).order_by(ShopifyWebhookEvent.created_at.desc()).limit(200)
    )).all()
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    return {
        "endpoint": "/api/v1/webhooks/shopify/products",
        "signature_verification": "HMAC-SHA256",
        "write_enabled": False,
        "recent_events": len(rows),
        "counts": counts,
        "items": [
            {
                "webhook_id": row.webhook_id,
                "topic": row.topic,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "created_at": row.created_at,
                "processed_at": row.processed_at,
            }
            for row in rows
        ],
        "notice": "Webhook delivery is stored and processed safely; SAP business writes are not enabled.",
    }


@app.get("/api/v1/sap/status")
async def sap_status() -> dict[str, Any]:
    """Verify SAP S/4HANA Cloud shared sandbox with a read-only probe."""
    return await sap.get_status()


@app.get("/api/v1/sap/capabilities")
async def sap_capabilities() -> dict[str, Any]:
    """Return explicit sandbox capabilities and the reason SAP writes are unavailable."""
    return sap.get_capabilities()


@app.get("/api/v1/sap/business-partners")
async def sap_business_partners(
    top: int = Query(default=10, ge=1, le=50),
    include_details: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await sap.get_collection(
            "business-partners",
            top=top,
            expand="to_BusinessPartnerAddress,to_BusinessPartnerRole" if include_details else None,
        )
    except SAPAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/v1/sap/products")
async def sap_products(
    top: int = Query(default=10, ge=1, le=50),
    include_details: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await sap.get_collection(
            "products",
            top=top,
            expand="to_Description,to_Plant,to_ProductUnitsOfMeasure" if include_details else None,
        )
    except SAPAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/v1/sap/sales-orders")
async def sap_sales_orders(
    top: int = Query(default=10, ge=1, le=50),
    include_details: bool = Query(default=False),
) -> dict[str, Any]:
    try:
        return await sap.get_collection(
            "sales-orders",
            top=top,
            expand="to_Item,to_Partner" if include_details else None,
        )
    except SAPAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


@app.get("/api/v1/sap/material-stock")
async def sap_material_stock(
    top: int = Query(default=10, ge=1, le=50),
    expand_details: bool = Query(default=True),
) -> dict[str, Any]:
    """Read SAP material stock and, optionally, its plant/storage-location quantities."""
    try:
        return await sap.get_collection(
            "material-stock",
            top=top,
            expand="to_MatlStkInAcctMod" if expand_details else None,
            order_by="Material",
        )
    except SAPAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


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


async def build_sap_product_preview(max_products: int) -> dict[str, Any]:
    if not settings.sap_is_configured:
        raise HTTPException(status_code=409, detail="SAP sandbox credentials are not configured.")
    try:
        source_payload = await shopify.get_all_products(max_products=max_products)
        sap_payload = await sap.get_collection("products", top=50)
    except ShopifyAPIError as exc:
        raise HTTPException(status_code=502, detail=f"Shopify product read failed: {exc}") from None
    except SAPAPIError as exc:
        raise HTTPException(status_code=502, detail=f"SAP product read failed: {exc}") from None

    preview = build_shopify_product_preview(source_payload.get("items", []))
    sap_products = sap_payload.get("items", [])
    # SAP's Product field is SAP's own product identifier, not automatically a Shopify SKU.
    # Only exact identifier matches are shown; no SKU-to-product equivalence is assumed.
    sap_by_product_id = {
        str(row.get("Product") or "").strip(): row
        for row in sap_products
        if row.get("Product") is not None
    }
    exact_matches = 0
    for product in preview["items"]:
        for variant in product["variants"]:
            key = str(variant.get("sku") or "").strip()
            match = sap_by_product_id.get(key) if key else None
            variant["sap_product_match"] = (
                {
                    "product_id": str(match.get("Product")),
                    "product_type": match.get("ProductType"),
                    "product_group": match.get("ProductGroup"),
                    "base_unit": match.get("BaseUnit"),
                    "match_method": "exact_sap_product_id",
                }
                if match else None
            )
            variant["proposed_action"] = "link_candidate_review" if match else "mapping_required"
            if match:
                exact_matches += 1

    preview["target"] = "SAP S/4HANA Cloud"
    preview["sap_lookup"] = {
        "checked": True,
        "records_checked": len(sap_products),
        "record_limit": 50,
        "exact_identifier_matches": exact_matches,
        "message": "SAP Product IDs were compared exactly with Shopify SKUs. Product IDs are not assumed to be SKUs; unmatched records require an explicit customer-approved mapping.",
    }
    preview["source_pagination"] = {
        "products_fetched": source_payload["count"],
        "truncated": bool(source_payload.get("has_next_page")),
        "max_products": max_products,
    }
    preview["mode"] = "read_only_preview"
    preview["writes_supported"] = False
    preview["writes_performed"] = 0
    if source_payload.get("has_next_page"):
        preview["notice"] = (
            f"Partial preview: only the first {source_payload['count']} Shopify products were reviewed. "
            "SAP sandbox lookup is limited to 50 sample products. No records were created or modified."
        )
    else:
        preview["notice"] = (
            "Read-only SAP mapping preview. SAP Product IDs are not presumed to equal Shopify SKUs. "
            "The shared SAP sandbox supports reads only; no records were created or modified."
        )
    return preview


@app.get("/api/v1/shopify/products/mapping-preview")
async def shopify_product_mapping_preview(
    max_products: int = Query(default=1000, ge=1, le=5000),
) -> dict[str, Any]:
    return await build_sap_product_preview(max_products)


@app.post("/api/v1/sync/previews/shopify-products-to-sap")
async def create_shopify_to_sap_product_preview(
    max_products: int = Query(default=1000, ge=1, le=5000),
    session: AsyncSession = Depends(get_db_session),
) -> dict[str, Any]:
    preview = await build_sap_product_preview(max_products)
    now = datetime.now(timezone.utc)
    summary = preview["summary"]
    run = SyncRun(
        source_provider="shopify",
        target_provider="sap_s4hana",
        entity_type="product",
        mode="read_only_preview",
        status="preview_only",
        total_records=summary["products_reviewed"],
        succeeded_records=preview["sap_lookup"]["exact_identifier_matches"],
        failed_records=summary["needs_review"],
        started_at=now,
        finished_at=now,
        correlation_id=uuid4().hex,
    )
    run.events = [
        SyncEvent(
            severity="warning" if item["issues"] else "info",
            entity_type="product",
            source_record_id=item.get("source_record_id"),
            event_code="SAP_MAPPING_REVIEW_REQUIRED" if item["issues"] else "SAP_READ_ONLY_MAPPING_PREVIEW",
            message="Product requires data review before SAP mapping." if item["issues"] else "Product included in read-only SAP mapping preview; no write attempted.",
            details={"issue_codes": [issue["code"] for issue in item["issues"]]},
        )
        for item in preview["items"]
    ]
    session.add(run)
    try:
        await session.commit()
        await session.refresh(run)
    except Exception:
        await session.rollback()
        raise HTTPException(status_code=503, detail="The SAP mapping preview completed, but its audit record could not be saved.") from None
    preview["run_id"] = str(run.id)
    preview["status"] = run.status
    return preview


@app.post("/api/v1/sync/shopify-products-to-sap")
async def sync_shopify_products_to_sap(execute: bool = Query(default=False)) -> dict[str, Any]:
    """SAP write route is deliberately blocked until a customer-authorized SAP tenant exists."""
    if execute:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "SAP_WRITES_NOT_AVAILABLE",
                "reason_code": "PUBLIC_SANDBOX_READ_ONLY",
                "message": "Write execution is blocked because the public SAP Business Accelerator Hub sandbox is read-only. This is an expected environment restriction, not a connection failure. No SAP or Shopify records were modified.",
                "sandbox": True,
                "writes_supported": False,
                "retryable": False,
                "next_step": "Use the read-only mapping preview now; enable write execution only after connecting and verifying an authorized customer SAP S/4HANA Cloud tenant.",
            },
        )
    return await build_sap_product_preview(1000)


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
