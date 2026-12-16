[Reading 43 lines from start (total: 43 lines, 0 remaining)]

# Shopify development-store setup for NEXAFAB SyncCore

Store: `nexafab-syncore.myshopify.com`

## 1. Install the existing app

Use the existing Dev Dashboard app whose Client ID matches the original NEXAFAB Shopify credential note. Do not create a second app with a different Client ID.

1. Open the Shopify Dev Dashboard and select **Apps**.
2. Open the existing NEXAFAB app.
3. Open **Versions** and select **Create a version**.
4. Grant the scopes required for the features being tested: `read_products`, `read_inventory`, `read_locations`, and `read_orders` as applicable.
5. Release the version and install/approve it on `nexafab-syncore.myshopify.com`.
6. Reopen SyncCore → **Integrations** and refresh the connection status.

## 2. Add synthetic demo products

Use active products with unique SKUs. Example test identifiers:

| Product title | Variant | SKU |
|---|---|---|
| NEXAFAB Demo Cable | Default Title | NEXA-DEMO-001 |
| NEXAFAB Demo Adapter | Default Title | NEXA-DEMO-002 |
| NEXAFAB Demo Kit | Black | NEXA-DEMO-003-BLK |
| NEXAFAB Demo Kit | White | NEXA-DEMO-003-WHT |

Use synthetic data only. Do not enter real customer or client data.

## 3. Verify the source and mapping

1. Confirm Shopify shows **Connected** in SyncCore.
2. Open **Shopify data** and refresh the product list.
3. Open **Product mapping** and run a read-only preview.
4. Review exact identifier candidates and any data-quality warnings.
5. Use **Run & save preview** to persist the audit record.

The preview compares Shopify SKU values with SAP's Product identifier only as an exact string match. It does not assume those fields are semantically equivalent. The shared SAP sandbox is limited to 50 product sample records and does not support writes.

## Official Shopify references

- [Create apps using the Dev Dashboard](https://shopify.dev/docs/apps/build/dev-dashboard/create-apps-using-dev-dashboard)
- [Manage app access scopes](https://shopify.dev/docs/apps/build/authentication-authorization/manage-access-scopes)
- [Shopify API access scopes](https://shopify.dev/docs/api/usage/access-scopes)
