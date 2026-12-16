[Reading 90 lines from start (total: 90 lines, 0 remaining)]

# SAP S/4HANA Cloud integration

NEXAFAB SyncCore currently connects to SAP's shared Business Accelerator Hub sandbox. This is a public sample environment, not a private NEXAFAB tenant or a customer's production system. The connection is explicitly read-only.

## Local configuration

Set these values in `%USERPROFILE%\.nexafab-synccore\.env`:

```dotenv
SAP_SANDBOX_BASE_URL=https://sandbox.api.sap.com/s4hanacloud
SAP_API_KEY=your-sap-api-key
SYNC_WRITE_ENABLED=false
SAP_WRITE_ENABLED=false
```

Keep the API key in the protected local environment file. Do not commit it, put it in source code, or paste it into chat.

## Verified read-only resources

- Business Partners: `API_BUSINESS_PARTNER/A_BusinessPartner`
- Products: `API_PRODUCT_SRV/A_Product`
- Sales Orders: `API_SALES_ORDER_SRV/A_SalesOrder`
- Material Stock: `API_MATERIAL_STOCK_SRV/A_MaterialStock`
- Material stock accounting positions are retrieved through the supported `to_MatlStkInAcctMod` expansion.
- Product descriptions, plant records and units of measure can be read through allow-listed product expansions.
- Business-partner addresses and roles can be read through allow-listed partner expansions.
- Sales-order items and partner assignments can be read through allow-listed sales-order expansions.

The connector uses the sandbox `APIKey` request header and OData V2 collection responses. Collection requests are capped at 50 parent records. Material-stock requests include plant/storage-location position details. Returned stock quantities are SAP sample data and must not be treated as a customer's live inventory.

## SyncCore endpoints

- `GET /api/v1/sap/status` — verify sandbox access and report the supported read-only resource list.
- `GET /api/v1/sap/business-partners?top=10&include_details=true`
- `GET /api/v1/sap/products?top=10&include_details=true`
- `GET /api/v1/sap/sales-orders?top=10&include_details=true`
- `GET /api/v1/sap/material-stock?top=10&expand_details=true`
- `POST /api/v1/sync/previews/shopify-products-to-sap` — read-only Shopify/SAP product mapping preview.
- `GET /api/v1/sync/runs` and `GET /api/v1/sync/runs/{run_id}/events` — persisted preview audit history.

All SAP collection responses identify themselves as sandbox/read-only and return `writes_supported: false`. The connector only exposes allow-listed collection paths; it does not accept arbitrary SAP URLs or arbitrary OData expansion expressions.

## Product mapping policy

SAP's `Product` property is SAP's product identifier. It is not automatically equivalent to a Shopify SKU. SyncCore reports only exact identifier matches; other records require an explicit mapping agreed with the SAP customer. The sandbox sample is limited to 50 products, so it is not a complete duplicate check for a customer's catalogue.

## What is implemented without write access

- Read-only access to product, business-partner, sales-order and material-stock sample collections.
- Expanded material stock by plant/storage location, including stock quantity and unit.
- Shopify product retrieval and identifier comparison against SAP's sample product IDs.
- Read-only previews, persistent run records and per-product audit events.
- Safe webhook/event persistence and retry processing without dispatching SAP business writes.
- Explicit sandbox/read-only capability reporting and a hard block on the SAP execute route.

## What is deliberately not enabled

- Creating, updating or deleting SAP products, business partners, sales orders, stock or material documents.
- Writing Shopify changes back from SAP.
- Treating a successful preview or exact ID match as proof that a record was written.
- Using public sandbox sample data as a complete catalogue, stock balance, or production duplicate check.

Both `SYNC_WRITE_ENABLED` and `SAP_WRITE_ENABLED` remain false. The execute route rejects SAP writes while the shared sandbox is configured. Changing environment flags alone does not add missing write support and must not be used to bypass this guard.

## Next engineering stages

1. Build a canonical product/inventory/order data model and explicit field-mapping profiles independent of either vendor.
2. Add richer read-side reconciliation: product descriptions, units of measure, plant-level product data, stock positions, customer/partner links and order-line relationships where the sandbox exposes them.
3. Add deterministic validation, mapping rules, conflict reports, idempotency keys, dry-run diffs and replayable audit events.
4. Add a separate customer-tenant connection profile with tenant-specific base URL, approved authentication, communication arrangement, scopes/roles, API versions and environment identity.
5. Implement write adapters only after the customer authorizes the target tenant and the relevant SAP API's operations, mandatory fields, CSRF/ETag behavior and business validations are verified.

SAP's current documentation recommends Product (Version 2), OData V4, for most product entities, while retaining Product Master (A2X), OData V2, for specific text entities. The current shared sandbox product reader remains on the already verified OData V2 endpoint. A future V4 adapter must be separately configured and tested; it must not be assumed available just because the API is documented.

## Production/customer connection

A customer must authorize access to its SAP tenant and arrange the relevant inbound communication scenario, authentication method, roles/scopes and API endpoints. The tenant owner or SAP administrator must provide the approved configuration securely. SyncCore can then be adapted and tested against that authorized environment.

The public sandbox does not provide customer tenant permissions. No customer production system is currently connected.

## SAP Business One

SAP Business One is not the same API surface as S/4HANA Cloud. A separate Business One connector and authorized test environment will be required; do not assume this S/4HANA OData connector is compatible with Business One.

## Official SAP references

- [Material Stock API operations](https://help.sap.com/docs/SAP_S4HANA_CLOUD/3f57e7df4a114edabffe8b2d581a59ed/dfc5b3e292874297843ed6cfb08eb83a.html)
- [Material stock list example](https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE/eb2a39dd0c124fed8252f684002d55e1/7ea9425c8c304cf1b698f03912b993eb.html)
- [Product Master API guidance](https://help.sap.com/docs/SAP_S4HANA_CLOUD/7f47a6d9441c46ac86c96fd27f6015f0/74aa2b58a333a107e10000000a441470.html)
- [Product API V2 operations and ETags](https://help.sap.com/docs/SAP_S4HANA_CLOUD/3c916ef10fc240c9afc594b346ffaf77/26089fa7cff8499d81c57bdcb51fe694.html)
