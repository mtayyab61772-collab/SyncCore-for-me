"""Live PostgreSQL + RabbitMQ smoke test for workspace event orchestration.

Run inside the API container after migrations and worker deployment:
python /app/backend/tests/run_workspace_event_live_smoke.py
"""
import asyncio
from uuid import uuid4

import httpx
from sqlalchemy import delete, select

from app.core.auth import AuthenticatedIdentity, get_current_identity
from app.database import session_factory
from app.main import app
from app.models import (
    IntegrationConnection,
    IntegrationEvent,
    IntegrationEventOutbox,
    Workspace,
    WorkspaceMember,
)


async def main() -> None:
    if session_factory is None:
        raise RuntimeError("DATABASE_URL must be configured.")

    nonce = uuid4().hex
    workspace_slug = f"phase512-smoke-{nonce[:16]}"
    subject = f"phase512-smoke-user-{nonce[:12]}"
    provider_event_id = f"phase512-contact-{nonce}"
    workspace_id = None
    connection_id = None
    event_key = None

    async with session_factory() as session:
        workspace = Workspace(
            name=f"Phase 5.12 smoke {nonce[:8]}",
            slug=workspace_slug,
        )
        session.add(workspace)
        await session.flush()
        connection = IntegrationConnection(
            workspace_id=workspace.id,
            provider="example_crm",
            external_account_id=f"crm-test-{nonce[:12]}",
            display_name="Temporary Phase 5.12 smoke connector",
            status="connected",
            configuration_json={},
            sync_enabled=False,
        )
        member = WorkspaceMember(
            workspace_id=workspace.id,
            identity_provider="phase512-smoke-issuer",
            external_user_id=subject,
            role="owner",
            status="active",
        )
        session.add_all([connection, member])
        await session.commit()
        workspace_id = workspace.id
        connection_id = connection.id

    async def override_identity():
        return AuthenticatedIdentity(
            subject=subject,
            issuer="phase512-smoke-issuer",
        )

    app.dependency_overrides[get_current_identity] = override_identity
    try:
        body = {
            "event_id": provider_event_id,
            "entity_type": "contact",
            "external_record_id": f"contact-{nonce[:16]}",
            "event_type": "contact.updated",
            "source_version": "smoke-version-1",
            "schema_version": "1",
            "trace_id": f"trace-{nonce[:16]}",
            "payload": {
                "name": "Temporary Smoke Contact",
                "source": "test_only",
            },
        }
        url = (
            f"/api/v1/workspaces/{workspace_id}/connections/"
            f"{connection_id}/events"
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://synccore.internal",
        ) as client:
            accepted = await client.post(url, json=body)
            if accepted.status_code != 202:
                raise AssertionError(f"Event ingestion failed: {accepted.status_code} {accepted.text}")
            accepted_data = accepted.json()
            if accepted_data.get("route") != "record":
                raise AssertionError(f"Unexpected event route: {accepted_data}")

            event_key = accepted_data["event_key"]
            duplicate = await client.post(url, json=body)
            if duplicate.status_code != 202 or not duplicate.json().get("duplicate"):
                raise AssertionError(f"Idempotency check failed: {duplicate.status_code} {duplicate.text}")

            history = await client.get(f"/api/v1/workspaces/{workspace_id}/events")
            if history.status_code != 200 or not any(
                item["event_key"] == event_key for item in history.json().get("items", [])
            ):
                raise AssertionError(f"Workspace event history did not expose the event: {history.text}")

            processed = None
            outbox = None
            for _ in range(35):
                await asyncio.sleep(1)
                async with session_factory() as session:
                    processed = await session.scalar(
                        select(IntegrationEvent).where(IntegrationEvent.event_key == event_key)
                    )
                    outbox = await session.scalar(
                        select(IntegrationEventOutbox).where(IntegrationEventOutbox.event_key == event_key)
                    )
                if processed and processed.status == "pipeline_processed" and outbox and outbox.status == "published":
                    break

            if processed is None or processed.status != "pipeline_processed":
                raise AssertionError(
                    f"Worker did not complete the normalized record event: {getattr(processed, 'status', None)}"
                )
            if outbox is None or outbox.status != "published":
                raise AssertionError(
                    f"Outbox delivery was not confirmed: {getattr(outbox, 'status', None)}"
                )
            if processed.workspace_id != workspace_id or processed.connection_id != connection_id:
                raise AssertionError("Workspace or connection identity was not preserved in the event ledger.")
            if outbox.workspace_id != workspace_id or outbox.connection_id != connection_id:
                raise AssertionError("Workspace or connection identity was not preserved in the outbox.")

            broker_status = await client.get("/api/v1/events/status")
            if broker_status.status_code != 200:
                raise AssertionError(f"Event status endpoint failed: {broker_status.status_code}")
            status = broker_status.json()
            record_queue = next(
                (item for item in status.get("queue_metrics", []) if item.get("name") == "record.events"),
                None,
            )
            if not record_queue or record_queue.get("consumers", 0) < 1:
                raise AssertionError("The generic record.events queue has no active worker consumer.")

            print({
                "workspace_ingestion": "PASS",
                "duplicate_suppression": "PASS",
                "workspace_event_history": "PASS",
                "generic_record_route": "record.events",
                "outbox_status": outbox.status,
                "worker_status": processed.status,
                "attempts": processed.attempts,
                "record_queue_consumers": record_queue["consumers"],
                "event_key": event_key,
            })
    finally:
        app.dependency_overrides.pop(get_current_identity, None)
        async with session_factory() as session:
            if event_key:
                await session.execute(
                    delete(IntegrationEventOutbox).where(IntegrationEventOutbox.event_key == event_key)
                )
                await session.execute(
                    delete(IntegrationEvent).where(IntegrationEvent.event_key == event_key)
                )
            if connection_id:
                await session.execute(
                    delete(IntegrationConnection).where(IntegrationConnection.id == connection_id)
                )
            if workspace_id:
                await session.execute(
                    delete(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
                )
                await session.execute(
                    delete(Workspace).where(Workspace.id == workspace_id)
                )
            await session.commit()


if __name__ == "__main__":
    asyncio.run(main())