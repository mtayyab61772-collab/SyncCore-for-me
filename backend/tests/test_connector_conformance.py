"""Qualification tests for the universal connector conformance harness."""
from uuid import uuid4

import pytest

from app.core.connector_contracts import ConnectionContext
from app.core.connector_sdk import ConnectorManifest
from support.connector_conformance import (
    ConnectorConformanceCase,
    ReadConnectorConformance,
)
from support.sandbox_connector import SandboxReadConnector


class TestSandboxConnectorConformance(ReadConnectorConformance):
    @pytest.fixture
    def connector_case(self):
        context = ConnectionContext(
            connection_id=uuid4(),
            workspace_id=uuid4(),
            provider="sandbox_connector",
            external_account_id="sandbox-account-001",
            configuration={"environment": "test"},
            credential_ref="secret://test-only-reference",
        )
        manifest = ConnectorManifest(
            provider="sandbox_connector",
            display_name="SyncCore Conformance Sandbox",
            category="testing",
            version="1.0.0",
            entities=("contacts", "products"),
            auth_methods=("none",),
            capabilities=("read", "schema_discovery"),
            multi_account_safe=True,
        )
        return ConnectorConformanceCase(
            manifest=manifest,
            connector=SandboxReadConnector(context),
            context=context,
            entity_types=("contacts", "products"),
        )


def test_sandbox_connector_is_not_registered_as_a_production_provider():
    from app.core.connector_registry import get_connector_registry

    providers = {item.provider for item in get_connector_registry().list()}
    assert "sandbox_connector" not in providers


@pytest.mark.asyncio
async def test_sandbox_connector_rejects_out_of_range_limits_and_bad_cursors():
    from support.sandbox_connector import SandboxConnectorError

    context = ConnectionContext(
        connection_id=uuid4(),
        workspace_id=uuid4(),
        provider="sandbox_connector",
        external_account_id="sandbox-account-002",
    )
    connector = SandboxReadConnector(context)

    with pytest.raises(SandboxConnectorError, match="Page limit"):
        await connector.fetch("contacts", context, limit=101)
    with pytest.raises(SandboxConnectorError, match="cursor"):
        await connector.fetch("contacts", context, cursor="../private")