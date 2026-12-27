import { useCallback, useMemo, useState } from "react";
import UniversalSyncPlanner from "./UniversalSyncPlanner";
import EventSyncRoutes from "./EventSyncRoutes";
import UniversalMappingWorkbench from "./UniversalMappingWorkbench";
import UniversalDestinationWorkbench from "./UniversalDestinationWorkbench";
import {
  AlertCircle, CheckCircle2, Database, KeyRound, Link2, LoaderCircle,
  LockKeyhole, RefreshCw, ShieldCheck, Store, Trash2, Wifi,
} from "lucide-react";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
type Provider = "generic_rest" | "woocommerce" | "erpnext" | "hubspot" | "salesforce";
type AnyRecord = Record<string, any>;
type Workspace = { id: string; name: string; role: string; slug: string };
type Connection = {
  id: string;
  provider: string;
  external_account_id: string;
  display_name: string | null;
  status: string;
  sync_enabled: boolean;
  credential_configured: boolean;
  configured_entities?: string[];
  auth_type?: string | null;
  capabilities?: AnyRecord;
  created_at?: string;
};

const providerEntities: Record<Provider, string[]> = {
  generic_rest: [],
  woocommerce: ["products", "orders"],
  erpnext: [
    "product", "contact", "company", "customer", "supplier", "address",
    "location", "warehouse", "inventory_balance", "sales_order",
    "purchase_order", "shipment", "invoice", "payment", "employee",
  ],
  hubspot: ["contact", "company"],
  salesforce: ["contact", "company"],
};

function errorMessage(payload: AnyRecord, fallback: string) {
  if (typeof payload?.detail === "string") return payload.detail;
  if (typeof payload?.detail?.message === "string") return payload.detail.message;
  return fallback;
}

function dateLabel(value?: string) {
  if (!value) return "Not verified";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default function WorkspaceConnections() {
  const [token, setToken] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [connections, setConnections] = useState<Connection[]>([]);
  const [selectedConnectionId, setSelectedConnectionId] = useState("");
  const [provider, setProvider] = useState<Provider>("woocommerce");
  const [displayName, setDisplayName] = useState("");
  const [wooStoreUrl, setWooStoreUrl] = useState("");
  const [wooConsumerKey, setWooConsumerKey] = useState("");
  const [wooConsumerSecret, setWooConsumerSecret] = useState("");
  const [wooWebhookSecret, setWooWebhookSecret] = useState("");
  const [erpNextSiteUrl, setErpNextSiteUrl] = useState("");
  const [erpNextApiKey, setErpNextApiKey] = useState("");
  const [erpNextApiSecret, setErpNextApiSecret] = useState("");
  const [hubspotPortalId, setHubspotPortalId] = useState("");
  const [hubspotToken, setHubspotToken] = useState("");
  const [hubspotWebhookSecret, setHubspotWebhookSecret] = useState("");
  const [salesforceInstanceUrl, setSalesforceInstanceUrl] = useState("");
  const [salesforceToken, setSalesforceToken] = useState("");
  const [restBaseUrl, setRestBaseUrl] = useState("");
  const [restEntitiesJson, setRestEntitiesJson] = useState('{"contacts": "/v1/contacts", "companies": "/v1/companies"}');
  const [restResponseKey, setRestResponseKey] = useState("data");
  const [restAuthType, setRestAuthType] = useState<"bearer" | "api_key_header" | "basic">("bearer");
  const [restAuthHeader, setRestAuthHeader] = useState("X-API-Key");
  const [restToken, setRestToken] = useState("");
  const [restApiKey, setRestApiKey] = useState("");
  const [restUsername, setRestUsername] = useState("");
  const [restPassword, setRestPassword] = useState("");
  const [entityType, setEntityType] = useState("products");
  const [dataResult, setDataResult] = useState<AnyRecord | null>(null);
  const [schemaResult, setSchemaResult] = useState<AnyRecord | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const selectedWorkspace = useMemo(
    () => workspaces.find((item) => item.id === workspaceId),
    [workspaces, workspaceId],
  );
  const selectedConnection = useMemo(
    () => connections.find((item) => item.id === selectedConnectionId) || null,
    [connections, selectedConnectionId],
  );
  const canManage = ["owner", "admin"].includes(selectedWorkspace?.role || "");
  const entities = selectedConnection
    ? selectedConnection.provider === "generic_rest"
      ? selectedConnection.configured_entities || []
      : providerEntities[selectedConnection.provider as Provider] || []
    : [];

  const request = useCallback(async <T = AnyRecord,>(path: string, init?: RequestInit): Promise<T> => {
    const headers = new Headers(init?.headers);
    if (token.trim()) headers.set("Authorization", "Bearer " + token.trim());
    const response = await fetch(API_BASE + path, { ...init, headers });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(errorMessage(payload, "Request failed (" + response.status + ")."));
    }
    return payload as T;
  }, [token]);

  const loadConnections = useCallback(async (targetWorkspaceId = workspaceId) => {
    if (!targetWorkspaceId) return;
    setBusy("connections");
    setError("");
    try {
      const result = await request<{ items: Connection[] }>(
        "/api/v1/workspaces/" + targetWorkspaceId + "/connections",
      );
      const items = result.items || [];
      setConnections(items);
      const active = items.find((item) => item.id === selectedConnectionId) || items[0];
      setSelectedConnectionId(active?.id || "");
      setEntityType(active
        ? active.provider === "generic_rest"
          ? (active.configured_entities?.[0] || "")
          : active.provider === "erpnext" ? "product" : active.provider === "hubspot" ? "contact" : "products"
        : "products");
      setMessage(items.length + " workspace connection(s) loaded.");
    } catch (e) {
      setConnections([]);
      setSelectedConnectionId("");
      setError(e instanceof Error ? e.message : "Unable to load workspace connections.");
    } finally {
      setBusy("");
    }
  }, [request, workspaceId, selectedConnectionId]);

  const loadWorkspaces = useCallback(async () => {
    if (!token.trim()) {
      setError("Enter your externally issued workspace access token first.");
      return;
    }
    setBusy("workspaces");
    setError("");
    setMessage("");
    try {
      const result = await request<{ items: Workspace[] }>("/api/v1/workspaces");
      const items = result.items || [];
      setWorkspaces(items);
      if (!items.length) {
        setWorkspaceId("");
        setConnections([]);
        setSelectedConnectionId("");
        setMessage("No active workspaces are available for this identity.");
        return;
      }
      const target = items.find((item) => item.id === workspaceId) || items[0];
      setWorkspaceId(target.id);
      await loadConnections(target.id);
      setMessage("Authorized workspaces loaded. " + target.name + " is selected.");
    } catch (e) {
      setWorkspaces([]);
      setWorkspaceId("");
      setConnections([]);
      setSelectedConnectionId("");
      setError(e instanceof Error ? e.message : "Unable to load authorized workspaces.");
    } finally {
      setBusy("");
    }
  }, [token, request, workspaceId, loadConnections]);

  const addConnection = useCallback(async () => {
    if (!workspaceId) {
      setError("Load and select a workspace first.");
      return;
    }
    if (provider === "hubspot" && !/^[0-9]{3,20}$/.test(hubspotPortalId.trim())) {
      setError("Enter the numeric HubSpot portal ID (3–20 digits).");
      return;
    }
    let salesforceHost = "";
    if (provider === "salesforce") {
      try {
        const instance = new URL(salesforceInstanceUrl.trim());
        if (instance.protocol !== "https:" || instance.port && instance.port !== "443"
          || instance.username || instance.password || instance.search || instance.hash
          || !["", "/"].includes(instance.pathname)
          || !instance.hostname.toLowerCase().endsWith(".salesforce.com")) {
          throw new Error("Use your Salesforce HTTPS instance URL (a *.salesforce.com host), without path, credentials or query.");
        }
        salesforceHost = instance.hostname.toLowerCase();
      } catch (e) {
        setError(e instanceof Error ? e.message : "Check the Salesforce instance URL.");
        return;
      }
    }
    let genericRestConfiguration: AnyRecord | null = null;
    let genericRestHost = "";
    if (provider === "generic_rest") {
      try {
        const parsedUrl = new URL(restBaseUrl.trim());
        if (parsedUrl.protocol !== "https:" || parsedUrl.port && parsedUrl.port !== "443"
          || parsedUrl.username || parsedUrl.password || parsedUrl.search || parsedUrl.hash
          || !["", "/"].includes(parsedUrl.pathname)) {
          throw new Error("Use an HTTPS API origin only, without credentials, path, query or fragment.");
        }
        genericRestHost = parsedUrl.hostname.toLowerCase();
        const endpointMap = JSON.parse(restEntitiesJson);
        if (!endpointMap || Array.isArray(endpointMap) || typeof endpointMap !== "object") {
          throw new Error("Entity endpoints must be a JSON object of entity names and relative API paths.");
        }
        genericRestConfiguration = {
          base_url: parsedUrl.origin,
          entities: endpointMap,
          response_key: restResponseKey.trim() || "data",
          auth_type: restAuthType,
          ...(restAuthType === "api_key_header" ? { auth_header: restAuthHeader.trim() || "X-API-Key" } : {}),
        };
      } catch (e) {
        setError(e instanceof Error ? e.message : "Check the Generic REST API configuration.");
        return;
      }
    }
    setBusy("create");
    setError("");
    setMessage("");
    try {
      const body = provider === "woocommerce" ?  {
                provider,
                external_account_id: new URL(wooStoreUrl.trim()).hostname.toLowerCase(),
                display_name: displayName.trim() || new URL(wooStoreUrl.trim()).hostname.toLowerCase(),
                auth_type: "consumer_key_secret",
                configuration: { base_url: new URL(wooStoreUrl.trim()).href.replace(/\/$/, "") },
              }
            : provider === "erpnext"
              ? {
                  provider,
                  external_account_id: new URL(erpNextSiteUrl.trim()).hostname.toLowerCase(),
                  display_name: displayName.trim() || new URL(erpNextSiteUrl.trim()).hostname.toLowerCase(),
                  auth_type: "api_key_secret",
                  configuration: { base_url: new URL(erpNextSiteUrl.trim()).href.replace(/\/$/, "") },
                }
              : provider === "hubspot"
                ? {
                    provider,
                    external_account_id: hubspotPortalId.trim(),
                    display_name: displayName.trim() || "HubSpot portal " + hubspotPortalId.trim(),
                    auth_type: "private_app_token",
                    configuration: {},
                  }
                : provider === "salesforce"
                  ? {
                      provider,
                      external_account_id: salesforceHost,
                      display_name: displayName.trim() || "Salesforce · " + salesforceHost,
                      auth_type: "access_token",
                      configuration: { instance_url: new URL(salesforceInstanceUrl.trim()).origin },
                    }
                : {
              provider,
              external_account_id: genericRestHost,
              display_name: displayName.trim() || genericRestHost,
              auth_type: restAuthType,
              configuration: genericRestConfiguration,
            };
      const created = await request<Connection>(
        "/api/v1/workspaces/" + workspaceId + "/connections",
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
      );
      setDisplayName("");
      setWooStoreUrl("");
      setErpNextSiteUrl("");
      setHubspotPortalId("");
      setSalesforceInstanceUrl("");
      await loadConnections(workspaceId);
      setSelectedConnectionId(created.id);
      setEntityType(provider === "generic_rest"
        ? Object.keys((genericRestConfiguration?.entities || {}))[0] || ""
        : provider === "erpnext" ? "product" : provider === "hubspot" || provider === "salesforce" ? "contact" : "products");
      setMessage("Connection registered. Add its credentials, then run verification.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to register this connection.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, provider, displayName, wooStoreUrl, erpNextSiteUrl, hubspotPortalId, salesforceInstanceUrl, restBaseUrl, restEntitiesJson, restResponseKey, restAuthType, restAuthHeader, request, loadConnections]);

  const saveCredentials = useCallback(async () => {
    if (!workspaceId || !selectedConnection) return;
    const credentials: Record<string, string> = selectedConnection.provider === "woocommerce" ?  {
              consumer_key: wooConsumerKey.trim(),
              consumer_secret: wooConsumerSecret,
              ...(wooWebhookSecret.trim() ? { webhook_secret: wooWebhookSecret.trim() } : {}),
            }
          : selectedConnection.provider === "erpnext"
            ? { api_key: erpNextApiKey.trim(), api_secret: erpNextApiSecret }
            : selectedConnection.provider === "hubspot"
              ? {
                  private_app_token: hubspotToken.trim(),
                  ...(hubspotWebhookSecret.trim() ? { webhook_secret: hubspotWebhookSecret.trim() } : {}),
                }
              : selectedConnection.provider === "salesforce"
                ? { access_token: salesforceToken.trim() }
              : selectedConnection.auth_type === "bearer"
          ? { token: restToken }
          : selectedConnection.auth_type === "api_key_header"
            ? { api_key: restApiKey }
            : { username: restUsername.trim(), password: restPassword };
    if (Object.values(credentials).some((value) => !value.trim())) {
      setError("Complete all required credential fields before saving.");
      return;
    }
    setBusy("credentials");
    setError("");
    setMessage("");
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id + "/credentials",
        { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ credentials }) },
      );
      setWooConsumerKey("");
      setWooConsumerSecret("");
      setWooWebhookSecret("");
      setErpNextApiKey("");
      setErpNextApiSecret("");
      setHubspotToken("");
      setHubspotWebhookSecret("");
      setSalesforceToken("");
      setRestToken("");
      setRestApiKey("");
      setRestUsername("");
      setRestPassword("");
      await loadConnections(workspaceId);
      setMessage(result.message || "Credentials encrypted and stored. Run verification next.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to store credentials securely.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, wooConsumerKey, wooConsumerSecret, wooWebhookSecret, erpNextApiKey, erpNextApiSecret, hubspotToken, hubspotWebhookSecret, salesforceToken, restToken, restApiKey, restUsername, restPassword, request, loadConnections]);

  const verifyConnection = useCallback(async () => {
    if (!workspaceId || !selectedConnection) return;
    setBusy("verify");
    setError("");
    setMessage("");
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id + "/verify",
        { method: "POST" },
      );
      await loadConnections(workspaceId);
      setMessage(result.message || (result.connected ? "Connection verified." : "Connection verification failed."));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Connection verification failed.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, request, loadConnections]);

  const revokeCredentials = useCallback(async () => {
    if (!workspaceId || !selectedConnection) return;
    if (!window.confirm("Revoke the stored credentials for this connection? SyncCore will no longer be able to use them.")) return;
    setBusy("revoke");
    setError("");
    setMessage("");
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id + "/credentials",
        { method: "DELETE" },
      );
      setDataResult(null);
      await loadConnections(workspaceId);
      setMessage(result.message || "Credentials revoked. Synchronization remains disabled.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to revoke credentials.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, request, loadConnections]);

  const readProviderData = useCallback(async () => {
    if (!workspaceId || !selectedConnection) return;
    setBusy("data");
    setError("");
    setDataResult(null);
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id
          + "/data/" + encodeURIComponent(entityType) + "?limit=25",
      );
      setDataResult(result);
      setMessage("Read-only data request completed. No provider records were changed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to read provider data.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, entityType, request]);

  const discoverSchema = useCallback(async () => {
    if (!workspaceId || !selectedConnection || !["generic_rest", "woocommerce", "erpnext", "hubspot", "salesforce"].includes(selectedConnection.provider) || !entityType) return;
    setBusy("schema");
    setError("");
    setSchemaResult(null);
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id
          + "/schemas/" + encodeURIComponent(entityType) + "/discover",
        { method: "POST" },
      );
      setSchemaResult(result);
      setMessage("Schema discovered and sanitized snapshot saved. Sample values were not stored.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to discover this entity schema.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, entityType, request]);

  const statusIsConnected = selectedConnection?.status === "connected";

  return (
    <div className="wc-workbench">
      <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">WORKSPACE AUTHENTICATION</div><h2>Select an authorized workspace</h2></div>
          <LockKeyhole size={19} />
        </div>
        <div className="wc-auth-row">
          <label className="semantic-field wc-token-field">
            <span>Externally issued workspace access token</span>
            <input
              type="password"
              autoComplete="off"
              value={token}
              onChange={(event) => {
                setToken(event.target.value);
                setWorkspaces([]);
                setWorkspaceId("");
                setConnections([]);
                setSelectedConnectionId("");
                setEntityType("products");
                setDataResult(null);
                setMessage("");
                setError("");
              }}
              placeholder="Paste workspace JWT access token"
            />
          </label>
          <button className="button button-primary wc-action-button" onClick={() => void loadWorkspaces()} disabled={busy !== "" || !token.trim()}>
            {busy === "workspaces" ? <LoaderCircle className="spin" size={15} /> : <ShieldCheck size={15} />}
            Load workspaces
          </button>
          <label className="semantic-field">
            <span>Active workspace</span>
            <select value={workspaceId} onChange={(event) => {
              const nextId = event.target.value;
              setWorkspaceId(nextId);
              setConnections([]);
              setSelectedConnectionId("");
              setEntityType("products");
              setDataResult(null);
              if (nextId) void loadConnections(nextId);
            }}>
              <option value="">Select workspace</option>
              {workspaces.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.role}</option>)}
            </select>
          </label>
          <button className="button button-secondary wc-action-button" onClick={() => void loadConnections()} disabled={busy !== "" || !workspaceId}>
            <RefreshCw size={15} /> Refresh
          </button>
        </div>
        <p className="muted-copy wc-security-note">
          The token is held only in this page's memory and is not saved to browser storage. Provider credentials are submitted to the dedicated encrypted credential endpoint and cleared from the form after a successful save.
        </p>
        <div className="wc-note">
          <ShieldCheck size={15} />
          <span>Workspace adapters available in this build: WooCommerce, ERPNext, HubSpot, Salesforce and Generic REST. Additional software can be supported through the vendor-neutral connector SDK.</span>
        </div>
      </section>

      <section className="wc-columns">
        <div className="panel-card">
          <div className="section-heading compact">
            <div><div className="eyebrow">REGISTER A CONNECTOR</div><h2>Add a workspace connection</h2></div>
            <Link2 size={19} />
          </div>
          <div className="wc-form-grid">
            <label className="semantic-field">
              <span>Provider</span>
              <select value={provider} onChange={(event) => setProvider(event.target.value as Provider)}>
                <option value="generic_rest">Generic REST API · Read-only</option>
                <option value="woocommerce">WooCommerce · Read-only</option>
                <option value="erpnext">ERPNext · Read-only</option>
                <option value="hubspot">HubSpot CRM · Read-only</option>
                <option value="salesforce">Salesforce CRM · Read-only</option>
              </select>
            </label>
            {provider === "woocommerce" && <label className="semantic-field">
              <span>WooCommerce store URL</span>
              <input value={wooStoreUrl} onChange={(event) => setWooStoreUrl(event.target.value)} placeholder="https://store.example.com" />
            </label>}
            {provider === "erpnext" && <label className="semantic-field">
              <span>ERPNext / Frappe site URL</span>
              <input value={erpNextSiteUrl} onChange={(event) => setErpNextSiteUrl(event.target.value)} placeholder="https://erp.example.com" />
            </label>}
            {provider === "hubspot" && <label className="semantic-field">
              <span>HubSpot portal ID</span>
              <input value={hubspotPortalId} onChange={(event) => setHubspotPortalId(event.target.value.replace(/[^0-9]/g, ""))} placeholder="12345678" inputMode="numeric" />
            </label>}
            {provider === "salesforce" && <label className="semantic-field">
              <span>Salesforce instance URL</span>
              <input value={salesforceInstanceUrl} onChange={(event) => setSalesforceInstanceUrl(event.target.value)} placeholder="https://your-domain.my.salesforce.com" />
            </label>}
            {provider === "generic_rest" && <>
              <label className="semantic-field">
                <span>HTTPS API origin</span>
                <input value={restBaseUrl} onChange={(event) => setRestBaseUrl(event.target.value)} placeholder="https://api.example.com" />
              </label>
              <label className="semantic-field">
                <span>Response array field</span>
                <input value={restResponseKey} onChange={(event) => setRestResponseKey(event.target.value)} placeholder="data" />
              </label>
              <label className="semantic-field">
                <span>Authentication method</span>
                <select value={restAuthType} onChange={(event) => setRestAuthType(event.target.value as "bearer" | "api_key_header" | "basic")}>
                  <option value="bearer">Bearer token</option>
                  <option value="api_key_header">API key header</option>
                  <option value="basic">HTTP Basic</option>
                </select>
              </label>
              {restAuthType === "api_key_header" && <label className="semantic-field">
                <span>API key header name</span>
                <input value={restAuthHeader} onChange={(event) => setRestAuthHeader(event.target.value)} placeholder="X-API-Key" />
              </label>}
              <label className="semantic-field wc-span-two">
                <span>Entity endpoint map (JSON)</span>
                <textarea rows={5} value={restEntitiesJson} onChange={(event) => setRestEntitiesJson(event.target.value)} spellCheck={false} />
              </label>
            </>}
            <label className="semantic-field">
              <span>Connection display name</span>
              <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder={provider === "woocommerce" ? "Main WooCommerce store" : provider === "erpnext" ? "Main ERPNext site" : provider === "hubspot" ? "HubSpot CRM account" : provider === "salesforce" ? "Salesforce CRM account" : "Customer REST API"} />
            </label>
          </div>
          <div className="wc-form-footer">
            <p className="muted-copy">
              {provider === "woocommerce"
                    ?  "Uses a workspace-specific WooCommerce REST API key pair over HTTPS. Only products and orders GET requests are enabled; writes and automatic sync remain disabled."
                    : provider === "erpnext"
                      ? "Uses a dedicated Frappe integration user with an API key/secret over HTTPS. Only allowlisted DocTypes are read; writes, arbitrary RPC and automatic sync remain disabled."
                      : provider === "hubspot"
                        ? "Uses a workspace-specific HubSpot private-app token. Only contacts and companies are read; deals, writes and automatic sync are disabled."
                        : provider === "salesforce"
                          ? "Uses a pre-issued Salesforce OAuth access token and the configured Salesforce instance URL. Only Contact and Account are queried; writes and automatic sync are disabled."
                    : "Read-only endpoint paths only. The API hostname must first be allowlisted by a SyncCore operator in SYNCCORE_GENERIC_REST_ALLOWED_HOSTS. Responses must be arrays of JSON objects and pagination uses limit/offset."}
            </p>
            <button className="button button-primary" onClick={() => void addConnection()} disabled={!canManage || busy !== "" || !workspaceId || (provider === "woocommerce" && !wooStoreUrl.trim()) || (provider === "erpnext" && !erpNextSiteUrl.trim()) || (provider === "hubspot" && !/^[0-9]{3,20}$/.test(hubspotPortalId.trim())) || (provider === "salesforce" && !salesforceInstanceUrl.trim()) || (provider === "generic_rest" && !restBaseUrl.trim())}>
              <Link2 size={15} /> Register connection
            </button>
          </div>
          {!canManage && workspaceId && <div className="wc-note"><ShieldCheck size={15} /> Workspace owner or admin permissions are required to register connections and manage credentials.</div>}
        </div>

        <div className="panel-card">
          <div className="section-heading compact">
            <div><div className="eyebrow">WORKSPACE CONNECTIONS</div><h2>Registered accounts</h2></div>
            <Database size={19} />
          </div>
          {connections.length ? <div className="wc-connection-list">
            {connections.map((connection) => {
              const active = connection.id === selectedConnectionId;
              const connected = connection.status === "connected";
              return (
                <button
                  type="button"
                  key={connection.id}
                  className={active ? "wc-connection-item selected" : "wc-connection-item"}
                  onClick={() => {
                    setSelectedConnectionId(connection.id);
                    setWooWebhookSecret("");
                    setHubspotWebhookSecret("");
                    setEntityType(connection.provider === "generic_rest"
                      ? (connection.configured_entities?.[0] || "")
                      : connection.provider === "erpnext" ? "product" : connection.provider === "hubspot" ? "contact" : "products");
                    setDataResult(null);
                    setError("");
                  }}
                >
                  <span className="wc-provider-icon">{connection.provider === "woocommerce" ? <Store size={18} /> : connection.provider === "generic_rest" ? <Link2 size={18} /> : <Database size={18} />}</span>
                  <span className="wc-connection-copy">
                    <strong>{connection.display_name || connection.provider}</strong>
                    <small>{connection.external_account_id}</small>
                    <small>{connection.credential_configured ? "Credentials stored" : "Credentials missing"} · Sync {connection.sync_enabled ? "enabled" : "disabled"}</small>
                  </span>
                  <span className={connected ? "status-label active" : "status-label archived"}>{connection.status.replaceAll("_", " ")}</span>
                </button>
              );
            })}
          </div> : <div className="empty-state wc-empty"><Link2 size={25} /><strong>No workspace connections loaded</strong><span>Load a workspace, then register a supported provider to begin.</span></div>}
        </div>
      </section>

      {selectedConnection && <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">CONNECTION CONTROL</div><h2>{selectedConnection.display_name || selectedConnection.provider}</h2></div>
          <span className={statusIsConnected ? "status-label active" : "status-label archived"}>{selectedConnection.status.replaceAll("_", " ")}</span>
        </div>
        <div className="wc-detail-grid">
          <div><span>Provider</span><strong>{selectedConnection.provider.toUpperCase().replaceAll("_", " ")}</strong></div>
          <div><span>Account identifier</span><strong>{selectedConnection.external_account_id}</strong></div>
          <div><span>Credentials</span><strong>{selectedConnection.credential_configured ? "Encrypted and stored" : "Not configured"}</strong></div>
          <div><span>Synchronization</span><strong>Disabled</strong></div>
        </div>
        <div className="wc-credential-area">
          <div className="wc-subheading"><KeyRound size={16} /><div><strong>Secure credential management</strong><small>{selectedConnection.credential_configured ? "Saving new values rotates the existing credentials." : "Credentials are stored outside the workspace database."}</small></div></div>
          {selectedConnection.provider === "woocommerce" ? <div className="wc-form-grid">
            <label className="semantic-field"><span>WooCommerce consumer key</span><input type="password" autoComplete="new-password" value={wooConsumerKey} onChange={(event) => setWooConsumerKey(event.target.value)} placeholder="ck_…" /></label>
            <label className="semantic-field"><span>WooCommerce consumer secret</span><input type="password" autoComplete="new-password" value={wooConsumerSecret} onChange={(event) => setWooConsumerSecret(event.target.value)} placeholder="cs_…" /></label>
            <label className="semantic-field wc-span-two"><span>WooCommerce webhook secret (optional)</span><input type="password" autoComplete="new-password" value={wooWebhookSecret} onChange={(event) => setWooWebhookSecret(event.target.value)} placeholder="Webhook signing secret" /><small className="muted-copy">Required only when receiving WooCommerce product/order webhooks. Keep the same value configured in WooCommerce.</small></label>
            <div className="wc-note wc-span-two"><ShieldCheck size={15} /><span>Webhook Delivery URL: <code>{API_BASE}/api/v1/webhooks/woocommerce/{selectedConnection.id}</code>. Configure Product created/updated or Order created/updated in WooCommerce and use the same webhook secret. Incoming deliveries are signature-verified and queued as read-only planning events.</span></div>
          </div> : selectedConnection.provider === "erpnext" ? <div className="wc-form-grid">
            <label className="semantic-field"><span>ERPNext API key</span><input type="password" autoComplete="new-password" value={erpNextApiKey} onChange={(event) => setErpNextApiKey(event.target.value)} placeholder="API key" /></label>
            <label className="semantic-field"><span>ERPNext API secret</span><input type="password" autoComplete="new-password" value={erpNextApiSecret} onChange={(event) => setErpNextApiSecret(event.target.value)} placeholder="API secret" /></label>
          </div> : selectedConnection.provider === "hubspot" ? <div className="wc-form-grid">
            <label className="semantic-field"><span>HubSpot private-app access token</span><input type="password" autoComplete="new-password" value={hubspotToken} onChange={(event) => setHubspotToken(event.target.value)} placeholder="Private app token" /></label>
            <label className="semantic-field wc-span-two"><span>HubSpot app client secret (optional; required for signed webhooks)</span><input type="password" autoComplete="new-password" value={hubspotWebhookSecret} onChange={(event) => setHubspotWebhookSecret(event.target.value)} placeholder="Developer app client secret" /><small className="muted-copy">Use the app client secret from your HubSpot developer app. It is stored separately from the private-app access token.</small></label>
            <div className="wc-note wc-span-two"><ShieldCheck size={15} /><span>Webhook Delivery URL: <code>{API_BASE}/api/v1/webhooks/hubspot/{selectedConnection.id}</code>. Configure Contact and Company creation and property-change subscriptions in the HubSpot app. Deletion subscriptions are not accepted until tombstone-aware planning is implemented. Signature v3 is required.</span></div>
          </div> : selectedConnection.provider === "salesforce" ? <div className="wc-form-grid">
            <label className="semantic-field"><span>Salesforce OAuth access token</span><input type="password" autoComplete="new-password" value={salesforceToken} onChange={(event) => setSalesforceToken(event.target.value)} placeholder="Access token" /></label>
          </div> : <div className="wc-form-grid">
            {selectedConnection.auth_type === "bearer" && <label className="semantic-field"><span>Bearer access token</span><input type="password" autoComplete="new-password" value={restToken} onChange={(event) => setRestToken(event.target.value)} placeholder="Access token" /></label>}
            {selectedConnection.auth_type === "api_key_header" && <label className="semantic-field"><span>API key value</span><input type="password" autoComplete="new-password" value={restApiKey} onChange={(event) => setRestApiKey(event.target.value)} placeholder="API key" /></label>}
            {selectedConnection.auth_type === "basic" && <>
              <label className="semantic-field"><span>Username</span><input type="password" autoComplete="new-password" value={restUsername} onChange={(event) => setRestUsername(event.target.value)} placeholder="Username" /></label>
              <label className="semantic-field"><span>Password</span><input type="password" autoComplete="new-password" value={restPassword} onChange={(event) => setRestPassword(event.target.value)} placeholder="Password" /></label>
            </>}
          </div>}
          <div className="wc-form-footer">
            <p className="muted-copy">Credentials are never displayed again by SyncCore. For WooCommerce and HubSpot, an omitted webhook secret keeps the previously stored secret during credential rotation. Keep original values in your approved secrets manager.</p>
            <button className="button button-primary" onClick={() => void saveCredentials()} disabled={!canManage || busy !== "" || (selectedConnection.provider === "woocommerce" ? !wooConsumerKey.trim() || !wooConsumerSecret.trim() : selectedConnection.provider === "erpnext" ? !erpNextApiKey.trim() || !erpNextApiSecret.trim() : selectedConnection.provider === "hubspot" ? !hubspotToken.trim() : selectedConnection.provider === "salesforce" ? !salesforceToken.trim() : selectedConnection.auth_type === "bearer" ? !restToken.trim() : selectedConnection.auth_type === "api_key_header" ? !restApiKey.trim() : !restUsername.trim() || !restPassword)}>
              {busy === "credentials" ? <LoaderCircle className="spin" size={15} /> : <LockKeyhole size={15} />} Store / rotate credentials
            </button>
          </div>
          <div className="wc-control-actions">
            <button className="button button-secondary" onClick={() => void verifyConnection()} disabled={!canManage || busy !== "" || !selectedConnection.credential_configured}>
              {busy === "verify" ? <LoaderCircle className="spin" size={15} /> : <Wifi size={15} />} Verify connection
            </button>
            <button className="button button-danger" onClick={() => void revokeCredentials()} disabled={!canManage || busy !== "" || !selectedConnection.credential_configured}>
              {busy === "revoke" ? <LoaderCircle className="spin" size={15} /> : <Trash2 size={15} />} Revoke credentials
            </button>
          </div>
        </div>
        {!canManage && <div className="wc-note"><ShieldCheck size={15} /> Only workspace owners and admins can store, rotate, verify or revoke credentials.</div>}
      </section>}

      {selectedConnection && <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">BOUNDED PROVIDER READ</div><h2>Workspace data explorer</h2></div>
          <Store size={19} />
        </div>
        <div className="wc-data-toolbar">
          <label className="semantic-field">
            <span>Data entity</span>
            <select value={entityType} onChange={(event) => { setEntityType(event.target.value); setDataResult(null); }}>
              {entities.map((entity) => <option key={entity} value={entity}>{entity.replaceAll("-", " ")}</option>)}
            </select>
          </label>
          <div className="wc-control-actions">
            <button className="button button-primary" onClick={() => void readProviderData()} disabled={busy !== "" || !statusIsConnected || !entityType}>
              {busy === "data" ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />} Load read-only data
            </button>
            {(selectedConnection.provider === "generic_rest" || selectedConnection.provider === "woocommerce" || selectedConnection.provider === "erpnext" || selectedConnection.provider === "hubspot") && <button className="button button-secondary" onClick={() => void discoverSchema()} disabled={busy !== "" || !statusIsConnected || !entityType}>
              {busy === "schema" ? <LoaderCircle className="spin" size={15} /> : <ShieldCheck size={15} />} Discover schema
            </button>}
          </div>
        </div>
        {!statusIsConnected && <div className="wc-note"><AlertCircle size={15} /> Verify this connection successfully before reading provider data.</div>}
        {schemaResult && <div className="wc-data-result">
          <div className="wc-result-heading"><span><ShieldCheck size={15} /> Sanitized schema snapshot saved</span><small>{schemaResult.provider} · {schemaResult.entity_type} · {schemaResult.schema_version}</small></div>
          <pre>{JSON.stringify(schemaResult.schema, null, 2)}</pre>
          <small className="muted-copy">Snapshot ID: {schemaResult.id} · Hash: {schemaResult.schema_hash} · Sample records inspected: {schemaResult.sample_count}. Record values were not stored.</small>
        </div>}
        {dataResult && <div className="wc-data-result">
          <div className="wc-result-heading"><span><CheckCircle2 size={15} /> Read-only response</span><small>{dataResult.provider} · {dataResult.entity_type} · limit 25</small></div>
          <pre>{JSON.stringify(dataResult.data, null, 2)}</pre>
        </div>}
        <div className="wc-readonly-note"><ShieldCheck size={15} /> This explorer exposes bounded GET operations only. It does not create, update or delete provider records, and connection synchronization remains disabled.</div>
      </section>}

      {workspaceId && token.trim() && <EventSyncRoutes
        workspaceId={workspaceId}
        token={token}
        connections={connections}
        canManage={canManage}
      />}

      {workspaceId && token.trim() && <UniversalSyncPlanner
        workspaceId={workspaceId}
        token={token}
        connections={connections}
      />}

      {workspaceId && token.trim() && <UniversalMappingWorkbench
        workspaceId={workspaceId}
        token={token}
        canManage={canManage}
      />}

      {workspaceId && token.trim() && <UniversalDestinationWorkbench
        workspaceId={workspaceId}
        token={token}
        canManage={canManage}
      />}

      {busy !== "" && <div className="semantic-busy"><LoaderCircle className="spin" size={15} /> Processing workspace connector request…</div>}
      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </div>
  );
}