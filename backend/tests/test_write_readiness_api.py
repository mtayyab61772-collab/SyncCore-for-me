from app.main import write_readiness


def test_write_readiness_exposes_provider_neutral_fail_closed_gates():
    result = __import__("asyncio").run(write_readiness())
    assert result["write_admitted_count"] == 0
    assert result["items"]
    assert all(item["write_admitted"] is False for item in result["items"])
    assert all(item["block_reason"] == "PROVIDER_WRITE_ADAPTER_UNAVAILABLE" for item in result["items"])
    assert all(len(item["policy_hash"]) == 64 for item in result["items"])
    keys = {(item["provider"], item["entity_type"]) for item in result["items"]}
    assert ("woocommerce", "product") in keys
    assert ("erpnext", "product") in keys