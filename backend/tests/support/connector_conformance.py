"""Reusable pytest contract suite for SyncCore ReadConnector adapters.

A provider's test module can subclass ReadConnectorConformance and supply a
ConnectorConformanceCase. The suite never invokes destination write methods.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from app.core.connector_contracts import (
    ConnectionContext,
    ConnectorPage,
    ReadConnector,
    SchemaDiscoveryConnector,
    WebhookIngestionConnector,
)
from app.core.connector_sdk import ConnectorManifest
from app.core.destination_write_contracts import DestinationWriteConnector


@dataclass(frozen=True, slots=True)
class ConnectorConformanceCase:
    manifest: ConnectorManifest
    connector: ReadConnector
    context: ConnectionContext
    entity_types: tuple[str, ...]


class ReadConnectorConformance:
    """Inherited tests for any adapter that advertises the shared read contract.

    Subclasses must provide a pytest fixture named connector_case. The fixture
    should use deterministic mocks or an explicitly authorized sandbox, never
    a production tenant.
    """

    @pytest.fixture
    def connector_case(self) -> ConnectorConformanceCase:
        raise NotImplementedError("Provide a connector_case fixture in the provider test module.")

    def test_manifest_and_adapter_identity_match(self, connector_case: ConnectorConformanceCase):
        case = connector_case
        assert case.manifest.provider == case.context.provider
        assert case.connector.provider == case.manifest.provider
        assert "read" in case.manifest.capabilities
        assert case.entity_types
        assert set(case.entity_types).issubset(set(case.manifest.entities))

    @pytest.mark.asyncio
    async def test_connection_verification_is_bound_to_external_account(
        self, connector_case: ConnectorConformanceCase
    ):
        case = connector_case
        result = await case.connector.verify_connection(case.context)
        assert result.connected is True
        if case.context.external_account_id is not None:
            assert result.account_id == case.context.external_account_id

    @pytest.mark.asyncio
    async def test_foreign_workspace_connection_context_is_rejected(
        self, connector_case: ConnectorConformanceCase
    ):
        from dataclasses import replace
        from uuid import uuid4

        case = connector_case
        foreign_contexts = (
            replace(case.context, workspace_id=uuid4()),
            replace(case.context, connection_id=uuid4()),
        )
        for foreign_context in foreign_contexts:
            with pytest.raises(Exception):
                await case.connector.verify_connection(foreign_context)

    @pytest.mark.asyncio
    async def test_fetch_is_bounded_and_pagination_terminates(
        self, connector_case: ConnectorConformanceCase
    ):
        case = connector_case
        page_limit = 2
        for entity_type in case.entity_types:
            cursor: str | None = None
            seen_cursors: set[str] = set()
            page_count = 0
            while True:
                page = await case.connector.fetch(
                    entity_type, case.context, cursor=cursor, limit=page_limit
                )
                assert isinstance(page, ConnectorPage)
                assert len(page.records) <= page_limit
                assert all(isinstance(record, dict) for record in page.records)
                page_count += 1
                assert page_count <= 50, "Connector pagination did not terminate within 50 pages."

                if page.has_more:
                    assert isinstance(page.next_cursor, str) and page.next_cursor
                    assert page.next_cursor != cursor
                    assert page.next_cursor not in seen_cursors
                    seen_cursors.add(page.next_cursor)
                    cursor = page.next_cursor
                else:
                    assert page.next_cursor is None
                    break

    @pytest.mark.asyncio
    async def test_declared_schema_discovery_capability_is_implemented(
        self, connector_case: ConnectorConformanceCase
    ):
        case = connector_case
        if "schema_discovery" not in case.manifest.capabilities:
            pytest.skip("Connector does not advertise schema discovery.")
        assert isinstance(case.connector, SchemaDiscoveryConnector)
        for entity_type in case.entity_types:
            schema: Any = await case.connector.discover_schema(entity_type, case.context)
            assert isinstance(schema, dict)
            assert schema, "Schema discovery must return a non-empty metadata object."

    def test_optional_manifest_capabilities_match_contracts(
        self, connector_case: ConnectorConformanceCase
    ):
        case = connector_case
        capabilities = set(case.manifest.capabilities)
        if "webhook_ingestion" in capabilities:
            assert isinstance(case.connector, WebhookIngestionConnector)
        if "write" in capabilities:
            assert isinstance(case.connector, DestinationWriteConnector)
        else:
            assert not isinstance(case.connector, DestinationWriteConnector), (
                "A connector must not expose a destination writer without declaring write capability."
            )