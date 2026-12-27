# Phase 5.30 — Shopify read-only provider qualification

## What was added

- Added a read-only qualification runner at `python -m app.services.shopify_qualification`.
- The runner checks authenticated shop identity against the configured workspace shop, required read/write product scopes, the Shopify ProductUpdateInput allowlist, ProductUpdateIdentifiers.id, Product read-back fields, and the productUpdate mutation argument contract.
- It emits a deterministic SHA-256 schema evidence fingerprint and failed-check list. It does not print credentials or issue a provider mutation.
- A successful technical schema check is explicitly **not** tenant qualification. The result keeps `tenant_qualified=false` and `live_write_admitted=false` until an operator separately confirms that the authenticated tenant is an approved development store and the capability policy is deliberately updated.

## Runtime findings on 24 December 2026

- The running API container reports Shopify not configured: no shop domain/client credentials are available to the application process.
- API version default is `2026-10`; `SHOPIFY_WRITE_ENABLED=false`.
- Live identity, scope and GraphQL schema checks could not run because credentials are absent from the container environment.
- Shopify Product remains blocked. No credentials were printed, no live write was attempted, and no provider data was modified.

## Run after configuring credentials

From the backend container/workdir:

```bash
python -m app.services.shopify_qualification
```

Review the returned authenticated domain, granted scopes, failed checks and schema fingerprint. Do not enable the writer solely because `status=checks_passed`; development-store attestation and a separate controlled qualification/test plan are still required.

## Credential configuration diagnosis

A host-side check confirmed that the expected `.env` file exists, but `SHOPIFY_SHOP_DOMAIN`, `SHOPIFY_CLIENT_ID`, and `SHOPIFY_CLIENT_SECRET` are present with empty values. Database and RabbitMQ passwords are populated. Do not paste Shopify secrets into chat; configure them locally, keep `SHOPIFY_WRITE_ENABLED=false`, then restart the API/worker containers before running the read-only qualification command.