import { useCallback, useMemo, useState } from "react";
import UniversalSyncPlanner from "./UniversalSyncPlanner";
import EventSyncRoutes from "./EventSyncRoutes";
import UniversalMappingWorkbench from "./UniversalMappingWorkbench";
import UniversalDestinationWorkbench from "./UniversalDestinationWorkbench";
import {
  AlertCircle,
  CheckCircle2,
  Database,
  KeyRound,
  Link2,
  LoaderCircle,
  LockKeyhole,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Wifi,
} from "lucide-react";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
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
  configured_entities: string[];
  auth_type?: string | null;
  capabilities?: AnyRecord;
  created_at?: string;
};

type AuthType = "bearer" | "api_key_header" | "basic" | "oauth2_client_credentials";

function errorMessage(payload: AnyRecord, fallback: string) {
  if (typeof payload?.detail === "string") return payload.detail;
  if (typeof payload?.detail?.message === "string") return payload.detail.message;
  return fallback;
}

function safeOrigin(value: string): URL {
  const parsed = new URL(value.trim());
  if (
    parsed.protocol !== "https:" ||
    (parsed.port && parsed.port !== "443") ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash ||
    !["", "/"].includes(parsed.pathname)
  ) {
    throw new Error("Use an HTTPS API origin only, without credentials, path, query or fragment.");
  }
  return parsed;
}

function parseEntityMap(value: string): Record<string, string> {
  const parsed = JSON.parse(value);
  if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") {
    throw new Error("Entity endpoints must be a JSON object of entity names and relative API paths.");
  }
  const entries = Object.entries(parsed);
  if (!entries.length) throw new Error("Configure at least one entity endpoint.");
  for (const [entity, path] of entries) {
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(entity) || typeof path !== "string" || !path.startsWith("/")) {
      throw new Error("Each entity needs a lowercase key and a relative API path beginning with '/'.");
    }
  }
  return parsed as Record<string, string>;
}

export default function WorkspaceConnections() {
  const [token, setToken] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [workspaceId, setWorkspaceId] = useState("");
  const [connections, setConnections] = useState<Connection[]>([]);
  const [selectedConnectionId, setSelectedConnectionId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [restBaseUrl, setRestBaseUrl] = useState("");
  const [restEntitiesJson, setRestEntitiesJson] = useState(
    '{"contact": "/v1/contacts", "company": "/v1/companies"}',
  );
  const [restResponseKey, setRestResponseKey] = useState("data");
  const [restAuthType, setRestAuthType] = useState<AuthType>("bearer");
  const [restAuthHeader, setRestAuthHeader] = useState("X-API-Key");
  const [oauthTokenPath, setOauthTokenPath] = useState("/oauth/token");
  const [oauthScopes, setOauthScopes] = useState("");
  const [restToken, setRestToken] = useState("");
  const [restApiKey, setRestApiKey] = useState("");
  const [restUsername, setRestUsername] = useState("");
  const [restPassword, setRestPassword] = useState("");
  const [oauthClientId, setOauthClientId] = useState("");
  const [oauthClientSecret, setOauthClientSecret] = useState("");
  const [entityType, setEntityType] = useState("");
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
  const entities = selectedConnection?.configured_entities || [];
  const statusIsConnected = selectedConnection?.status === "connected";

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
      setRestAuthType((active?.auth_type as AuthType) || "bearer");
      setSelectedConnectionId(active?.id || "");
      setEntityType(active?.configured_entities?.[0] || "");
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
    let origin: URL;
    let entityMap: Record<string, string>;
    try {
      origin = safeOrigin(restBaseUrl);
      entityMap = parseEntityMap(restEntitiesJson);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Check the API connection configuration.");
      return;
    }
    const configuration: AnyRecord = {
      base_url: origin.origin,
      entities: entityMap,
      response_key: restResponseKey.trim() || "data",
      auth_type: restAuthType,
      ...(restAuthType === "api_key_header" ? { auth_header: restAuthHeader.trim() || "X-API-Key" } : {}),
      ...(restAuthType === "oauth2_client_credentials"
        ? { oauth_token_path: oauthTokenPath.trim() || "/oauth/token", oauth_scopes: oauthScopes.trim() }
        : {}),
    };
    setBusy("create");
    setError("");
    setMessage("");
    try {
      const created = await request<Connection>(
        "/api/v1/workspaces/" + workspaceId + "/connections",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            provider: "generic_rest",
            external_account_id: origin.hostname.toLowerCase(),
            display_name: displayName.trim() || origin.hostname.toLowerCase(),
            auth_type: restAuthType,
            configuration,
          }),
        },
      );
      setDisplayName("");
      await loadConnections(workspaceId);
      setSelectedConnectionId(created.id);
      setEntityType(created.configured_entities?.[0] || Object.keys(entityMap)[0] || "");
      setMessage("API connection registered. Add credentials, then verify the account.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to register this API connection.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, restBaseUrl, restEntitiesJson, restResponseKey, restAuthType,
    restAuthHeader, oauthTokenPath, oauthScopes, displayName, request, loadConnections]);

  const credentialPayload = useCallback((): Record<string, string> => {
    if (restAuthType === "bearer") return { token: restToken.trim() };
    if (restAuthType === "api_key_header") return { api_key: restApiKey.trim() };
    if (restAuthType === "basic") return { username: restUsername.trim(), password: restPassword };
    return { client_id: oauthClientId.trim(), client_secret: oauthClientSecret };
  }, [restAuthType, restToken, restApiKey, restUsername, restPassword, oauthClientId, oauthClientSecret]);

  const clearCredentialInputs = useCallback(() => {
    setRestToken("");
    setRestApiKey("");
    setRestUsername("");
    setRestPassword("");
    setOauthClientId("");
    setOauthClientSecret("");
  }, []);

  const saveCredentials = useCallback(async () => {
    if (!workspaceId || !selectedConnection) return;
    const credentials = credentialPayload();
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
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ credentials }),
        },
      );
      clearCredentialInputs();
      await loadConnections(workspaceId);
      setMessage(result.message || "Credentials encrypted and stored. Run verification next.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to store credentials securely.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, credentialPayload, request, clearCredentialInputs, loadConnections]);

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
    if (!window.confirm("Revoke stored credentials for this API connection? SyncCore will no longer be able to use them.")) return;
    setBusy("revoke");
    setError("");
    setMessage("");
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id + "/credentials",
        { method: "DELETE" },
      );
      setDataResult(null);
      setSchemaResult(null);
      await loadConnections(workspaceId);
      setMessage(result.message || "Credentials revoked. Synchronization remains disabled.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to revoke credentials.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, request, loadConnections]);

  const readProviderData = useCallback(async () => {
    if (!workspaceId || !selectedConnection || !entityType) return;
    setBusy("data");
    setError("");
    setDataResult(null);
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/connections/" + selectedConnection.id
          + "/data/" + encodeURIComponent(entityType) + "?limit=25",
      );
      setDataResult(result);
      setMessage("Bounded read-only data request completed. No provider records were changed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to read this API entity.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, entityType, request]);

  const discoverSchema = useCallback(async () => {
    if (!workspaceId || !selectedConnection || !entityType) return;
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
      setError(e instanceof Error ? e.message : "Unable to discover this API schema.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, selectedConnection, entityType, request]);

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
                setEntityType("");
                setDataResult(null);
                setSchemaResult(null);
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
              setEntityType("");
              setDataResult(null);
              setSchemaResult(null);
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
          The token remains in this page's memory only. Connector credentials are stored through the encrypted workspace credential service and are never displayed again after saving.
        </p>
        <div className="wc-note">
          <ShieldCheck size={15} />
          <span>The universal connector runtime is vendor-neutral. This build includes a Generic REST baseline adapter; additional protocol-specific connectors must be installed as trusted SDK plugins.</span>
        </div>
      </section>

      <section className="wc-columns">
        <div className="panel-card">
          <div className="section-heading compact">
            <div><div className="eyebrow">REGISTER A CONNECTOR</div><h2>Add a Generic REST connection</h2></div>
            <Link2 size={19} />
          </div>
          <p className="muted-copy">Configure one API origin and map business entity keys to relative JSON endpoints. The operator must allowlist this hostname in the backend environment before registration.</p>
          <div className="wc-form-grid">
            <label className="semantic-field wc-span-two">
              <span>HTTPS API origin</span>
              <input value={restBaseUrl} onChange={(event) => setRestBaseUrl(event.target.value)} placeholder="https://api.example.com" />
            </label>
            <label className="semantic-field wc-span-two">
              <span>Entity endpoint map (JSON)</span>
              <textarea rows={5} value={restEntitiesJson} onChange={(event) => setRestEntitiesJson(event.target.value)} spellCheck={false} />
              <small className="muted-copy">Entity keys become canonical mapping source selectors. Values must be relative API paths.</small>
            </label>
            <label className="semantic-field">
              <span>Response array field</span>
              <input value={restResponseKey} onChange={(event) => setRestResponseKey(event.target.value)} placeholder="data" />
            </label>
            <label className="semantic-field">
              <span>Authentication method</span>
              <select value={restAuthType} onChange={(event) => setRestAuthType(event.target.value as AuthType)}>
                <option value="bearer">Bearer token</option>
                <option value="api_key_header">API key header</option>
                <option value="basic">HTTP Basic</option>
                <option value="oauth2_client_credentials">OAuth2 client credentials</option>
              </select>
            </label>
            {restAuthType === "api_key_header" && <label className="semantic-field">
              <span>API key header name</span>
              <input value={restAuthHeader} onChange={(event) => setRestAuthHeader(event.target.value)} placeholder="X-API-Key" />
            </label>}
            {restAuthType === "oauth2_client_credentials" && <>
              <label className="semantic-field">
                <span>OAuth2 token endpoint path</span>
                <input value={oauthTokenPath} onChange={(event) => setOauthTokenPath(event.target.value)} placeholder="/oauth/token" />
              </label>
              <label className="semantic-field">
                <span>OAuth2 scopes (optional)</span>
                <input value={oauthScopes} onChange={(event) => setOauthScopes(event.target.value)} placeholder="read:records" />
              </label>
            </>}
            <label className="semantic-field wc-span-two">
              <span>Connection display name</span>
              <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder="Customer business API" />
            </label>
          </div>
          <div className="wc-form-footer">
            <p className="muted-copy">Read-only HTTPS GET requests only. Redirects and private-network targets are blocked. Provider-specific authentication, pagination or webhook protocols require a separate SDK plugin.</p>
            <button className="button button-primary" onClick={() => void addConnection()} disabled={!canManage || busy !== "" || !workspaceId || !restBaseUrl.trim()}>
              <Link2 size={15} /> Register connection
            </button>
          </div>
          {!canManage && workspaceId && <div className="wc-note"><ShieldCheck size={15} /> Workspace owner or admin permissions are required to register connections and manage credentials.</div>}
        </div>

        <div className="panel-card">
          <div className="section-heading compact">
            <div><div className="eyebrow">WORKSPACE CONNECTIONS</div><h2>Registered API accounts</h2></div>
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
                    setRestAuthType((connection.auth_type as AuthType) || "bearer");
                    clearCredentialInputs();
                    setEntityType(connection.configured_entities?.[0] || "");
                    setDataResult(null);
                    setSchemaResult(null);
                    setError("");
                    setMessage("");
                  }}
                >
                  <span className="wc-provider-icon"><Database size={18} /></span>
                  <span className="wc-connection-copy">
                    <strong>{connection.display_name || connection.provider}</strong>
                    <small>{connection.external_account_id}</small>
                    <small>{connection.configured_entities?.length || 0} configured entities · {connection.credential_configured ? "Credentials stored" : "Credentials missing"}</small>
                  </span>
                  <span className={connected ? "status-label active" : "status-label archived"}>{connection.status.replaceAll("_", " ")}</span>
                </button>
              );
            })}
          </div> : <div className="empty-state wc-empty"><Link2 size={25} /><strong>No workspace connections loaded</strong><span>Load a workspace and register a Generic REST API connection.</span></div>}
        </div>
      </section>

      {selectedConnection && <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">CONNECTION CONTROL</div><h2>{selectedConnection.display_name || selectedConnection.provider}</h2></div>
          <span className={statusIsConnected ? "status-label active" : "status-label archived"}>{selectedConnection.status.replaceAll("_", " ")}</span>
        </div>
        <div className="wc-detail-grid">
          <div><span>Connector</span><strong>{selectedConnection.provider}</strong></div>
          <div><span>API host</span><strong>{selectedConnection.external_account_id}</strong></div>
          <div><span>Credentials</span><strong>{selectedConnection.credential_configured ? "Encrypted and stored" : "Not configured"}</strong></div>
          <div><span>Configured entities</span><strong>{entities.length}</strong></div>
        </div>
        <div className="wc-credential-area">
          <div className="wc-subheading"><KeyRound size={16} /><div><strong>Secure credential management</strong><small>{selectedConnection.credential_configured ? "Saving new values rotates the existing credentials." : "Credentials are stored outside the workspace database."}</small></div></div>
          <div className="wc-form-grid">
            {selectedConnection.auth_type === "bearer" && <label className="semantic-field wc-span-two"><span>Bearer access token</span><input type="password" autoComplete="new-password" value={restToken} onChange={(event) => setRestToken(event.target.value)} placeholder="Access token" /></label>}
            {selectedConnection.auth_type === "api_key_header" && <label className="semantic-field wc-span-two"><span>API key value</span><input type="password" autoComplete="new-password" value={restApiKey} onChange={(event) => setRestApiKey(event.target.value)} placeholder="API key" /></label>}
            {selectedConnection.auth_type === "basic" && <>
              <label className="semantic-field"><span>Username</span><input autoComplete="username" value={restUsername} onChange={(event) => setRestUsername(event.target.value)} placeholder="Username" /></label>
              <label className="semantic-field"><span>Password</span><input type="password" autoComplete="new-password" value={restPassword} onChange={(event) => setRestPassword(event.target.value)} placeholder="Password" /></label>
            </>}
            {selectedConnection.auth_type === "oauth2_client_credentials" && <>
              <label className="semantic-field"><span>OAuth2 client ID</span><input value={oauthClientId} onChange={(event) => setOauthClientId(event.target.value)} placeholder="Client ID" /></label>
              <label className="semantic-field"><span>OAuth2 client secret</span><input type="password" autoComplete="new-password" value={oauthClientSecret} onChange={(event) => setOauthClientSecret(event.target.value)} placeholder="Client secret" /></label>
            </>}
          </div>
          <div className="wc-form-footer">
            <p className="muted-copy">Credentials are never returned by the API. Store original values in your approved secrets manager.</p>
            <button className="button button-primary" onClick={() => void saveCredentials()} disabled={!canManage || busy !== ""}>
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
          <div><div className="eyebrow">BOUNDED API READ</div><h2>Workspace data explorer</h2></div>
          <Database size={19} />
        </div>
        <div className="wc-data-toolbar">
          <label className="semantic-field">
            <span>Configured entity</span>
            <select value={entityType} onChange={(event) => { setEntityType(event.target.value); setDataResult(null); setSchemaResult(null); }}>
              {entities.map((entity) => <option key={entity} value={entity}>{entity.replaceAll("_", " ")}</option>)}
            </select>
          </label>
          <div className="wc-control-actions">
            <button className="button button-primary" onClick={() => void readProviderData()} disabled={busy !== "" || !statusIsConnected || !entityType}>
              {busy === "data" ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />} Load read-only data
            </button>
            <button className="button button-secondary" onClick={() => void discoverSchema()} disabled={busy !== "" || !statusIsConnected || !entityType}>
              {busy === "schema" ? <LoaderCircle className="spin" size={15} /> : <ShieldCheck size={15} />} Discover schema
            </button>
          </div>
        </div>
        {!entities.length && <div className="wc-note"><AlertCircle size={15} /> This connection has no configured entity endpoints.</div>}
        {!statusIsConnected && <div className="wc-note"><AlertCircle size={15} /> Verify this connection successfully before reading data.</div>}
        {schemaResult && <div className="wc-data-result">
          <div className="wc-result-heading"><span><ShieldCheck size={15} /> Sanitized schema snapshot saved</span><small>{schemaResult.provider} · {schemaResult.entity_type} · {schemaResult.schema_version}</small></div>
          <pre>{JSON.stringify(schemaResult.schema, null, 2)}</pre>
          <small className="muted-copy">Snapshot ID: {schemaResult.id} · Hash: {schemaResult.schema_hash} · Sample records inspected: {schemaResult.sample_count}. Record values were not stored.</small>
        </div>}
        {dataResult && <div className="wc-data-result">
          <div className="wc-result-heading"><span><CheckCircle2 size={15} /> Read-only response</span><small>{dataResult.provider} | {dataResult.entity_type}</small></div>
          <pre>{JSON.stringify(dataResult.data, null, 2)}</pre>
        </div>}
        <div className="wc-readonly-note"><ShieldCheck size={15} /> This adapter exposes bounded GET operations only. It does not create, update or delete remote records, and connection synchronization remains disabled.</div>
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

      {workspaceId && token.trim() && <UniversalMappingWorkbench workspaceId={workspaceId} token={token} canManage={canManage} />}
      {workspaceId && token.trim() && <UniversalDestinationWorkbench
        workspaceId={workspaceId}
        token={token}
        canManage={canManage}
      />}
      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </div>
  );
}
