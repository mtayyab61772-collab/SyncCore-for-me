[Reading 17 lines from start (total: 17 lines, 0 remaining)]

from app.models import Base, ExternalRecordMapping, IntegrationAccount, ShopifyWebhookEvent, SyncEvent, SyncRun


def test_sync_core_persistence_schema_contains_core_tables():
    expected = {
        "integration_accounts",
        "external_record_mappings",
        "sync_runs",
        "sync_events",
        "shopify_webhook_events",
    }
    assert expected.issubset(set(Base.metadata.tables))
    assert ExternalRecordMapping.__table__.constraints
    assert IntegrationAccount.__tablename__ == "integration_accounts"
    assert SyncRun.__tablename__ == "sync_runs"
    assert SyncEvent.__tablename__ == "sync_events"
    assert ShopifyWebhookEvent.__tablename__ == "shopify_webhook_events"

[executed on device: DESKTOP-4C8LBMF (268e89c4-fa17-4b03-959e-10daa79d4576)]