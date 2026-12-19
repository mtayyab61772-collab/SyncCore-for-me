import { useCallback, useMemo, useState } from "react";
import {
  AlertCircle, CheckCircle2, Database, KeyRound, Link2, LoaderCircle,
  LockKeyhole, RefreshCw, ShieldCheck, Store, Trash2, Wifi,
} from "lucide-react";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
type Provider = "shopify" | "sap_s4hana";
type AnyRecord = Record<string, any>;
type Workspace = { id: string; name: string; role: string; slug: string };
type Connection = {
  id: string;
  provider: Provider;
  external_account_id: string;
  display_name: string | null;
  status: string;
  sync_enabled: boolean;
  credential_configured: boolean;
  capabilities?: AnyRecord;
  created_at?: string;
};

const providerEntities: Record<Provider, string[]> = {
  shopify: ["products", "orders", "inventory"],
  sap_s4hana: ["products", "business-partners", "sales-orders", "material-stock"],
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
  const [provider, setProvider] = useState<Provider>("shopify");
  const [shopDomain, setShopDomain] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [shopClientId, setShopClientId] = useState("");
  const [shopClientSecret, setShopClientSecret] = useState("");
  const [sapApiKey, setSapApiKey] = useState("");
  const [entityType, setEntityType] = useState("products");
  const [dataResult, setDataResult] = useState<AnyRecord | null>(null);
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
  const entities = selectedConnection ? providerEntities[selectedConnection.provider] : [];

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
      setSelectedConnectionId((current) =>
        items.some((item) => item.id === current) ? current : (items[0]?.id || ""),
      );
      setMessage(items.length + " workspace connection(s) loaded.");
    } catch (e) {
      setConnections([]);
      setSelectedConnectionId("");
      setError(e instanceof Error ? e.message : "Unable to load workspace connections.");
    } finally {
      setBusy("");
    }
  }, [request, workspaceId]);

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
    const domain = shopDomain.trim().toLowerCase();
    if (provider === "shopify" && !/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com$/.test(domain)) {
      setError("Enter the bare Shopify hostname, for example store-name.myshopify.com.");
      return;
    }
    setBusy("create");
    setError("");
    setMessage("");
    try {
      const body = provider === "shopify"
        ? {
            provider,
            external_account_id: domain,
            display_name: displayName.trim() || domain,
            auth_type: "shopify_client_credentials",
            configuration: { shop_domain: domain },
          }
        : {
            provider,
            external_account_id: "sap-public-sandbox",
            display_name: displayName.trim() || "SAP Public Sandbox",
            auth_type: "api_key",
            configuration: {},
          };
      const created = await request<Connection>(
        "/api/v1/workspaces/" + workspaceId + "/connections",
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
      );
      setDisplayName("");
      setShopDomain("");
      await loadConnections(workspaceId);
      setSelectedConnectionId(created.id);
      setMessage("Connection registered. Add its credentials, then run verification.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to register this connection.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, provider, shopDomain, displayName, request, loadConnections]);

  const saveCredentials = useCallback(async () => {
    if (!workspaceId || !selectedConnection) return;
    const credentials: Record<string, string> = selectedConnection.provider === "shopify"
      ? { client_id: shopClientId.trim(), client_secret: shopClientSecret }
      : { api_key: sapApiKey };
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
      setShopClientId("");
      setShopClientSecret("");
      setSapApiKey("");
      await loadConnections(workspaceId);
      setMessage(result.message || "Credentials encrypted and stored. Run verification next.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to store credentials securely.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, shopClientId, shopClientSecret, sapApiKey, request, loadConnections]);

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
                <option value="shopify">Shopify</option>
                <option value="sap_s4hana">SAP S/4HANA · Public sandbox</option>
              </select>
            </label>
            {provider === "shopify" && <label className="semantic-field">
              <span>Shopify store domain</span>
              <input value={shopDomain} onChange={(event) => setShopDomain(event.target.value)} placeholder="your-store.myshopify.com" />
            </label>}
            <label className="semantic-field">
              <span>Connection display name</span>
              <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder={provider === "shopify" ? "Main Shopify store" : "SAP Public Sandbox"} />
            </label>
          </div>
          <div className="wc-form-footer">
            <p className="muted-copy">
              {provider === "shopify"
                ? "Uses Shopify client credentials for the specified myshopify.com store."
                : "This connector is pinned to SAP's shared public sandbox. It is not a customer SAP production tenant."}
            </p>
            <button className="button button-primary" onClick={() => void addConnection()} disabled={!canManage || busy !== "" || !workspaceId || (provider === "shopify" && !shopDomain.trim())}>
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
                  onClick={() => { setSelectedConnectionId(connection.id); setEntityType("products"); setDataResult(null); setError(""); }}
                >
                  <span className="wc-provider-icon">{connection.provider === "shopify" ? <Store size={18} /> : <Database size={18} />}</span>
                  <span className="wc-connection-copy">
                    <strong>{connection.display_name || connection.provider}</strong>
                    <small>{connection.external_account_id}</small>
                    <small>{connection.credential_configured ? "Credentials stored" : "Credentials missing"} · Sync {connection.sync_enabled ? "enabled" : "disabled"}</small>
                  </span>
                  <span className={connected ? "status-label active" : "status-label archived"}>{connection.status.replaceAll("_", " ")}</span>
                </button>
              );
            })}
          </div> : <div className="empty-state wc-empty"><Link2 size={25} /><strong>No workspace connections loaded</strong><span>Load a workspace, then register Shopify or SAP to begin.</span></div>}
        </div>
      </section>

      {selectedConnection && <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">CONNECTION CONTROL</div><h2>{selectedConnection.display_name || selectedConnection.provider}</h2></div>
          <span className={statusIsConnected ? "status-label active" : "status-label archived"}>{selectedConnection.status.replaceAll("_", " ")}</span>
        </div>
        <div className="wc-detail-grid">
          <div><span>Provider</span><strong>{selectedConnection.provider === "shopify" ? "Shopify" : "SAP S/4HANA"}</strong></div>
          <div><span>Account identifier</span><strong>{selectedConnection.external_account_id}</strong></div>
          <div><span>Credentials</span><strong>{selectedConnection.credential_configured ? "Encrypted and stored" : "Not configured"}</strong></div>
          <div><span>Synchronization</span><strong>Disabled</strong></div>
        </div>
        <div className="wc-credential-area">
          <div className="wc-subheading"><KeyRound size={16} /><div><strong>Secure credential management</strong><small>{selectedConnection.credential_configured ? "Saving new values rotates the existing credentials." : "Credentials are stored outside the workspace database."}</small></div></div>
          {selectedConnection.provider === "shopify" ? <div className="wc-form-grid">
            <label className="semantic-field"><span>Shopify client ID</span><input type="password" autoComplete="new-password" value={shopClientId} onChange={(event) => setShopClientId(event.target.value)} placeholder="Client ID" /></label>
            <label className="semantic-field"><span>Shopify client secret</span><input type="password" autoComplete="new-password" value={shopClientSecret} onChange={(event) => setShopClientSecret(event.target.value)} placeholder="Client secret" /></label>
          </div> : <div className="wc-form-grid">
            <label className="semantic-field"><span>SAP API key</span><input type="password" autoComplete="new-password" value={sapApiKey} onChange={(event) => setSapApiKey(event.target.value)} placeholder="SAP Business Accelerator Hub API key" /></label>
          </div>}
          <div className="wc-form-footer">
            <p className="muted-copy">Credentials are never displayed again by SyncCore. Keep your original values in your approved secrets manager.</p>
            <button className="button button-primary" onClick={() => void saveCredentials()} disabled={!canManage || busy !== "" || (selectedConnection.provider === "shopify" ? !shopClientId.trim() || !shopClientSecret : !sapApiKey.trim())}>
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
          <button className="button button-primary" onClick={() => void readProviderData()} disabled={busy !== "" || !statusIsConnected}>
            {busy === "data" ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />} Load read-only sample data
          </button>
        </div>
        {!statusIsConnected && <div className="wc-note"><AlertCircle size={15} /> Verify this connection successfully before reading provider data.</div>}
        {dataResult && <div className="wc-data-result">
          <div className="wc-result-heading"><span><CheckCircle2 size={15} /> Read-only response</span><small>{dataResult.provider} · {dataResult.entity_type} · limit 25</small></div>
          <pre>{JSON.stringify(dataResult.data, null, 2)}</pre>
        </div>}
        <div className="wc-readonly-note"><ShieldCheck size={15} /> This explorer exposes bounded GET operations only. It does not create, update or delete provider records, and connection synchronization remains disabled.</div>
      </section>}

      {busy !== "" && <div className="semantic-busy"><LoaderCircle className="spin" size={15} /> Processing workspace connector request…</div>}
      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </div>
  );
}