import asyncio

from app.main import write_readiness


def test_write_readiness_is_empty_and_fail_closed_without_qualified_plugins():
    result = asyncio.run(write_readiness())
    assert result["write_admitted_count"] == 0
    assert result["items"] == []
    assert "No destination writer plugins" in result["notice"]
