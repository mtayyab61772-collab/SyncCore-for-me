"""Deterministic in-memory connector used only by the conformance test suite.

It performs no network calls, reads no secrets, and is never registered in the
production connector registry.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

from app.core.connector_contracts import (
    ConnectionCheck,
    ConnectionContext,
    ConnectorPage,
)


class SandboxConnectorError(ValueError):
    """Safe sandbox connector contract/configuration error."""


class SandboxReadConnector:
    """Workspace-bound, read-only example adapter with deterministic pagination."""

    provider = "sandbox_connector"
    _SUPPORTED_ENTITIES = frozenset({"contacts", "products"})

    def __init__(self, context: ConnectionContext) -> None:
        if context.provider != self.provider:
            raise SandboxConnectorError("Sandbox context provider does not match the adapter.")
        if not context.external_account_id:
            raise SandboxConnectorError("A sandbox external account ID is required.")
        self.context = context

    def _assert_context(self, context: ConnectionContext) -> None:
        if (
            context.workspace_id != self.context.workspace_id
            or context.connection_id != self.context.connection_id
            or context.provider != self.provider
            or context.external_account_id != self.context.external_account_id
        ):
            raise SandboxConnectorError(
                "Sandbox adapter context does not match the selected workspace connection."
            )

    def _records(self, entity_type: str) -> tuple[dict[str, Any], ...]:
        if entity_type not in self._SUPPORTED_ENTITIES:
            raise SandboxConnectorError("Sandbox supports contacts and products only.")

        workspace_tag = self.context.workspace_id.hex[:8]
        if entity_type == "contacts":
            return tuple(
                {
                    "id": f"sbx-{workspace_tag}-contact-{index:03d}",
                    "email": f"contact-{index}@{workspace_tag}.invalid",
                    "display_name": f"Sandbox Contact {index}",
                    "active": index % 2 == 0,
                }
                for index in range(1, 6)
            )
        return tuple(
            {
                "id": f"sbx-{workspace_tag}-product-{index:03d}",
                "sku": f"SBX-{workspace_tag}-{index:03d}",
                "title": f"Sandbox Product {index}",
                "stock_quantity": index * 3,
            }
            for index in range(1, 5)
        )

    async def verify_connection(self, context: ConnectionContext) -> ConnectionCheck:
        self._assert_context(context)
        return ConnectionCheck(
            connected=True,
            message="In-memory sandbox connection verified.",
            account_name="SyncCore Conformance Sandbox",
            account_id=self.context.external_account_id,
            granted_scopes=("read", "schema_discovery"),
        )

    async def fetch(
        self,
        entity_type: str,
        context: ConnectionContext,
        *,
        cursor: str | None = None,
        limit: int = 100,
    ) -> ConnectorPage:
        self._assert_context(context)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise SandboxConnectorError("Page limit must be an integer from 1 to 100.")
        records = self._records(entity_type)
        if cursor is None:
            offset = 0
        elif isinstance(cursor, str) and re.fullmatch(r"0|[1-9][0-9]{0,5}", cursor):
            offset = int(cursor)
        else:
            raise SandboxConnectorError("Sandbox pagination cursor is invalid.")
        if offset > len(records):
            raise SandboxConnectorError("Sandbox pagination cursor is outside the result set.")

        page_records = records[offset:offset + limit]
        next_offset = offset + len(page_records)
        has_more = next_offset < len(records)
        return ConnectorPage(
            records=page_records,
            next_cursor=str(next_offset) if has_more else None,
            has_more=has_more,
            metadata={
                "entity_type": entity_type,
                "limit": limit,
                "read_only": True,
                "sandbox": True,
            },
        )

    async def discover_schema(
        self,
        entity_type: str,
        context: ConnectionContext,
    ) -> Mapping[str, Any]:
        self._assert_context(context)
        records = self._records(entity_type)
        paths = sorted({key for record in records for key in record})
        fields = []
        for path in paths:
            values = [record.get(path) for record in records if path in record]
            types = sorted({
                "null" if value is None else
                "boolean" if isinstance(value, bool) else
                "integer" if isinstance(value, int) else
                "number" if isinstance(value, float) else
                "object" if isinstance(value, Mapping) else
                "array" if isinstance(value, list) else
                "string"
                for value in values
            })
            fields.append({
                "path": path,
                "types": types,
                "nullable": any(value is None for value in values),
            })
        schema_document = {
            "provider": self.provider,
            "entity_type": entity_type,
            "fields": fields,
        }
        schema_hash = hashlib.sha256(
            json.dumps(schema_document, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return {
            **schema_document,
            "schema_hash": schema_hash,
            "sample_count": len(records),
            "sample_values_persisted": False,
        }