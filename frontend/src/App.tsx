import { useCallback, useEffect, useState } from "react";
import {
  Activity, AlertCircle, ArrowLeftRight, Boxes, CheckCircle2, ChevronRight,
  Command, Database, ExternalLink, FileSearch, Layers3, Link2, LoaderCircle,
  RefreshCw, ShieldCheck, Store, XCircle, Zap,
} from "lucide-react";
import WorkspaceConnections from "./WorkspaceConnections";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
type AnyRecord = Record<string, any>;
type View = "overview" | "integrations" | "connections" | "semantic" | "history" | "events";

const nav: { id: View; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "integrations", label: "Integrations" },
  { id: "connections", label: "Workspace connections" },
  { id: "semantic", label: "Semantic mapping engine" },
  { id: "history", label: "Sync history" },
  { id: "events", label: "Event processing" },
];

async function api<T = AnyRecord>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof payload.detail === "string" ? payload.detail : payload.detail?.message;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return payload as T;
}

function Status({ connected, label }: { connected: boolean; label?: string }) {
  return <span className={connected ? "status-label active" : "status-label archived"}>{label || (connected ? "Connected" : "Not connected")}</span>;
}

function Metric({ label, value, note, icon: Icon }: { label: string; value: string | number; note: string; icon: any }) {
  return <article className="metric-card"><div className="metric-card-top"><span>{label}</span><Icon size={18} /></div><strong>{value}</strong><small>{note}</small></article>;
}

function fmt(value: any) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

export default function App() {
  const [view, setView] = useState<View>("overview");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [integrations, setIntegrations] = useState<AnyRecord[]>([]);
  const [connectorCatalog, setConnectorCatalog] = useState<AnyRecord[]>([]);
  const [writeReadiness, setWriteReadiness] = useState<AnyRecord[]>([]);
  const [readinessLoading, setReadinessLoading] = useState(false);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [runs, setRuns] = useState<AnyRecord[]>([]);
  const [selectedRun, setSelectedRun] = useState<AnyRecord | null>(null);
  const [eventSummary, setEventSummary] = useState<AnyRecord | null>(null);
  const [eventRows, setEventRows] = useState<AnyRecord[]>([]);
  const [semanticToken, setSemanticToken] = useState("");
  const [semanticWorkspaces, setSemanticWorkspaces] = useState<AnyRecord[]>([]);
  const [semanticWorkspaceId, setSemanticWorkspaceId] = useState("");
  const [semanticProvider, setSemanticProvider] = useState("generic_rest");
  const [semanticConcepts, setSemanticConcepts] = useState<AnyRecord[]>([]);
  const [semanticSchemas, setSemanticSchemas] = useState<AnyRecord[]>([]);
  const [semanticRules, setSemanticRules] = useState<AnyRecord[]>([]);
  const [semanticAudit, setSemanticAudit] = useState<AnyRecord[]>([]);
  const [semanticBusy, setSemanticBusy] = useState(false);
  const [semanticMessage, setSemanticMessage] = useState("");
  const [semanticNewSourcePath, setSemanticNewSourcePath] = useState("");
  const [semanticNewConceptId, setSemanticNewConceptId] = useState("");
  const [semanticNewTransforms, setSemanticNewTransforms] = useState("");
  const [semanticNewDescription, setSemanticNewDescription] = useState("");
  const [lastChecked, setLastChecked] = useState<Date | null>(null);

  const refreshStatus = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const integrationData = await api("/api/v1/integrations");
      setIntegrations(integrationData.items || []);
      setLastChecked(new Date());
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to refresh connection status."); }
    finally { setLoading(false); }
  }, []);

  const loadConnectorCatalog = useCallback(async () => {
    setCatalogLoading(true);
    try {
      const result = await api("/api/v1/connector-catalog");
      setConnectorCatalog(result.items || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load connector catalog.");
    } finally {
      setCatalogLoading(false);
    }
  }, []);

  const loadWriteReadiness = useCallback(async () => {
    setReadinessLoading(true);
    try {
      const result = await api("/api/v1/write-readiness");
      setWriteReadiness(result.items || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load provider write readiness.");
    } finally {
      setReadinessLoading(false);
    }
  }, []);

  const loadHistory = useCallback(async () => {
    setLoading(true); setError("");
    try { const result = await api("/api/v1/sync/runs?limit=50"); setRuns(result.items || []); }
    catch (e) { setError(e instanceof Error ? e.message : "Unable to load sync history."); }
    finally { setLoading(false); }
  }, []);

  const loadRunEvents = useCallback(async (run: AnyRecord) => {
    setSelectedRun({ ...run, events: [] });
    try { const result = await api(`/api/v1/sync/runs/${run.id}/events`); setSelectedRun({ ...run, events: result.items || [] }); }
    catch (e) { setError(e instanceof Error ? e.message : "Unable to load run events."); }
  }, []);

  const loadEvents = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [summary, rows] = await Promise.all([api("/api/v1/events/status"), api("/api/v1/events?limit=100")]);
      setEventSummary(summary); setEventRows(rows.events || []);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to load event processing."); }
    finally { setLoading(false); }
  }, []);

  const sendTestEvent = useCallback(async (simulateFailure: boolean) => {
    setLoading(true); setError("");
    try {
      await api("/api/v1/events/test", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ event_type: "order.test", entity_id: "PHASE1-TEST", simulate_failure: simulateFailure }),
      });
      await loadEvents();
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to publish test event."); }
    finally { setLoading(false); }
  }, [loadEvents]);

  const retryEvent = useCallback(async (id: string) => {
    setLoading(true); setError("");
    try { await api(`/api/v1/events/${id}/retry`, { method: "POST" }); await loadEvents(); }
    catch (e) { setError(e instanceof Error ? e.message : "Unable to retry event."); }
    finally { setLoading(false); }
  }, [loadEvents]);


  const semanticApi = useCallback(async <T = AnyRecord,>(path: string, init?: RequestInit): Promise<T> => {
    if (!semanticToken.trim()) throw new Error("Enter an externally issued workspace access token first.");
    const headers = new Headers(init?.headers);
    headers.set("Authorization", "Bearer " + semanticToken.trim());
    return api<T>(path, { ...init, headers });
  }, [semanticToken]);

  const loadSemanticWorkspaces = useCallback(async () => {
    setSemanticBusy(true); setSemanticMessage("");
    try {
      const result = await semanticApi<{ items: AnyRecord[] }>("/api/v1/workspaces");
      setSemanticWorkspaces(result.items || []);
      if (!semanticWorkspaceId && result.items?.length) setSemanticWorkspaceId(result.items[0].id);
      setSemanticMessage(result.items?.length
        ? result.items.length + " authorized workspace(s) loaded."
        : "No active workspaces are available for this identity.");
    } catch (e) {
      setSemanticMessage(e instanceof Error ? e.message : "Unable to load authorized workspaces.");
    } finally { setSemanticBusy(false); }
  }, [semanticApi, semanticWorkspaceId]);

  const refreshSemanticData = useCallback(async () => {
    if (!semanticWorkspaceId) {
      setSemanticMessage("Load and select a workspace first.");
      return;
    }
    setSemanticBusy(true); setSemanticMessage("");
    const base = "/api/v1/workspaces/" + semanticWorkspaceId + "/semantic-mapping";
    try {
      const [concepts, rules, schemas, audit] = await Promise.all([
        semanticApi<{ items: AnyRecord[] }>(base + "/concepts"),
        semanticApi<{ items: AnyRecord[] }>(base + "/rules"),
        semanticApi<{ items: AnyRecord[] }>(base + "/schemas"),
        semanticApi<{ items: AnyRecord[] }>(base + "/approval-history"),
      ]);
      setSemanticConcepts(concepts.items || []);
      setSemanticRules(rules.items || []);
      setSemanticSchemas(schemas.items || []);
      setSemanticAudit(audit.items || []);
      setSemanticMessage("Semantic mapping workspace data refreshed.");
    } catch (e) {
      setSemanticMessage(e instanceof Error ? e.message : "Unable to load semantic mapping data.");
    } finally { setSemanticBusy(false); }
  }, [semanticApi, semanticWorkspaceId]);

  const setSemanticApproval = useCallback(async (ruleId: string, approved: boolean) => {
    if (!semanticWorkspaceId) return;
    setSemanticBusy(true); setSemanticMessage("");
    try {
      await semanticApi(
        "/api/v1/workspaces/" + semanticWorkspaceId + "/semantic-mapping/rules/" + ruleId + "/approval",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            approved,
            note: approved ? "Approved from SyncCore semantic mapping dashboard." : "Rejected from SyncCore semantic mapping dashboard.",
          }),
        },
      );
      setSemanticMessage(approved ? "Mapping rule approved and audit recorded." : "Mapping rule rejected and audit recorded.");
      await refreshSemanticData();
    } catch (e) {
      setSemanticMessage(e instanceof Error ? e.message : "Unable to update mapping approval.");
    } finally { setSemanticBusy(false); }
  }, [semanticApi, semanticWorkspaceId, refreshSemanticData]);

  const createSemanticRule = useCallback(async () => {
    if (!semanticWorkspaceId || !semanticNewSourcePath.trim() || !semanticNewConceptId) {
      setSemanticMessage("Choose a concept and enter a source field path first.");
      return;
    }
    setSemanticBusy(true); setSemanticMessage("");
    try {
      const transforms = semanticNewTransforms.split(",").map((item) => item.trim()).filter(Boolean);
      await semanticApi(
        "/api/v1/workspaces/" + semanticWorkspaceId + "/semantic-mapping/rules?provider=" + semanticProvider,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_path: semanticNewSourcePath.trim(),
            concept_id: semanticNewConceptId,
            transforms,
            description: semanticNewDescription.trim(),
          }),
        },
      );
      setSemanticNewSourcePath("");
      setSemanticNewConceptId("");
      setSemanticNewTransforms("");
      setSemanticNewDescription("");
      setSemanticMessage("Custom mapping rule created in pending-review state.");
      await refreshSemanticData();
    } catch (e) {
      setSemanticMessage(e instanceof Error ? e.message : "Unable to create the mapping rule.");
    } finally { setSemanticBusy(false); }
  }, [semanticApi, semanticWorkspaceId, semanticProvider, semanticNewSourcePath,
      semanticNewConceptId, semanticNewTransforms, semanticNewDescription, refreshSemanticData]);

  useEffect(() => { void refreshStatus(); void loadConnectorCatalog(); }, [refreshStatus, loadConnectorCatalog]);
  useEffect(() => {
    if (view === "integrations" && connectorCatalog.length === 0) void loadConnectorCatalog();
    if (view === "integrations") void loadWriteReadiness();
    if (view === "history") void loadHistory();
    if (view === "events") void loadEvents();
  }, [view, connectorCatalog.length, loadConnectorCatalog, loadWriteReadiness, loadHistory, loadEvents]);

  const title = nav.find((item) => item.id === view)?.label || "Overview";

  const renderIntegration = (item: AnyRecord) => {
    const connected = Boolean(item.connected);
    const Icon = Boxes;
    return <article className="integration-card" key={item.key}>
      <div className="integration-card-top"><div className={`integration-brand ${item.key}`}><Icon size={21} /></div><Status connected={connected} /></div>
      <div className="integration-title-row"><div><h3>{item.name}</h3><p>{item.api}</p></div></div>
      <div className="integration-divider" />
      <div className="integration-card-bottom"><span>{connected ? "Connection verified" : item.configured ? "Configured · verification pending" : "Credentials not configured"}</span><ChevronRight size={16} /></div>
    </article>;
  };

  const renderOverview = () => <>
    <section className="welcome-panel"><div className="welcome-copy">
      <div className="welcome-kicker"><span /> VENDOR-NEUTRAL INTEGRATION PLATFORM</div>
      <h2>Connect business systems.<br /><em>Move data with confidence.</em></h2>
      <p>SyncCore is designed to connect the CRM, ERP, commerce, warehouse and other systems a business uses through reusable provider adapters and one consistent integration engine.</p>
      <button className="button button-primary" onClick={() => setView("integrations")}>Explore integrations <ChevronRight size={16} /></button>
    </div><div className="welcome-visual" aria-hidden="true"><div className="orbit orbit-one" /><div className="orbit orbit-two" /><div className="orbit-core"><Command size={27} /></div><div className="orbit-node node-api"><Boxes size={19} /></div><div className="orbit-node node-core"><Database size={19} /></div><div className="orbit-node node-data"><Boxes size={19} /></div></div></section>
    <section className="metric-grid">
      <Metric label="Connector definitions" value={connectorCatalog.length} note="Connector runtimes available" icon={Layers3} />
      <Metric label="Implemented adapters" value={connectorCatalog.filter((item) => ["implemented", "read_only"].includes(item.implementation_status)).length} note="Code readiness; live access varies" icon={Link2} />
      <Metric label="Configured integrations" value={integrations.filter((item) => Boolean(item.configured)).length} note="Environment credentials, not workspace account count" icon={ShieldCheck} />
      <Metric label="Planned / partial adapters" value={connectorCatalog.filter((item) => ["planned", "partial"].includes(item.implementation_status)).length} note="Connector implementation remains" icon={Boxes} />
    </section>
    <section className="section-block"><div className="section-heading"><div><div className="eyebrow">CONNECTED SYSTEMS</div><h2>Integration health</h2></div><button className="text-button" onClick={() => setView("integrations")}>View all <ChevronRight size={15} /></button></div><div className="integration-grid">{integrations.map(renderIntegration)}</div></section>
    <section className="section-block bottom-grid">
      <div className="panel-card"><div className="section-heading compact"><div><div className="eyebrow">DATA MOVEMENT</div><h2>How SyncCore works</h2></div><Layers3 size={19} /></div><div className="flow-list">
        <div className="flow-step"><span className="flow-icon"><Store size={17} /></span><div><strong>Business systems</strong><small>CRM · ERP · commerce · accounting · WMS · SCM · TMS</small></div></div>
        <div className="flow-line"><ArrowLeftRight size={14} /><span>Installed provider adapters</span></div>
        <div className="flow-step main-flow"><span className="flow-icon"><Layers3 size={17} /></span><div><strong>SyncCore integration engine</strong><small>Canonical data · deterministic mapping · validation · routing</small></div></div>
        <div className="flow-line"><ArrowLeftRight size={14} /><span>Events · queues · controlled sync</span></div>
        <div className="flow-step"><span className="flow-icon"><Database size={17} /></span><div><strong>Any supported destination</strong><small>Provider-specific capabilities and permissions apply</small></div></div>
      </div></div>
      <div className="panel-card"><div className="section-heading compact"><div><div className="eyebrow">CURRENT CAPABILITY</div><h2>Verified platform status</h2></div><ShieldCheck size={19} /></div><div className="capability-list">
        <div><span className="cap-icon"><Activity size={16} /></span><div><strong>Auditable workspace workflows</strong><small>Persistent mapping, approval, sync-run and event records are implemented.</small></div><CheckCircle2 size={15} /></div>
        <div><span className="cap-icon"><ShieldCheck size={16} /></span><div><strong>Execution controls enforced</strong><small>Destination writes remain disabled unless a qualified adapter, authorization and safety checks pass.</small></div><Status connected={false} label="Writes gated" /></div>
      </div></div>
    </section>
  </>;

  const renderIntegrations = () => <>
    <div className="integration-grid large-grid">{integrations.map(renderIntegration)}</div>
    <section className="panel-card data-panel">
      <div className="table-toolbar">
        <div><div className="eyebrow">UNIVERSAL CONNECTOR REGISTRY</div><div className="record-count">{connectorCatalog.length} connector definitions</div></div>
        <button className="button button-secondary" onClick={() => void loadConnectorCatalog()} disabled={catalogLoading}>
          <RefreshCw size={15} /> {catalogLoading ? "Refreshing…" : "Refresh catalog"}
        </button>
      </div>
      <div className="table-scroll">
        <table>
          <thead><tr><th>Platform</th><th>Category</th><th>Implementation</th><th>Supported entities</th><th>Multi-account</th></tr></thead>
          <tbody>{connectorCatalog.map((item) => <tr key={item.provider}>
            <td><strong>{item.display_name}</strong><small className="table-subline">{item.provider}</small></td>
            <td>{item.category}</td>
            <td><Status connected={["implemented", "read_only"].includes(item.implementation_status)} label={String(item.implementation_status).replaceAll("_", " ")} /></td>
            <td>{item.supported_entities?.length ? item.supported_entities.join(", ") : "Not implemented"}</td>
            <td>{item.multi_account_ready ? "Ready" : "Not yet"}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <div className="connection-message">The catalog describes the connector runtimes installed in this deployment. Additional protocols and application APIs are supported through trusted plugins implementing the universal connector SDK.</div>
    </section>
    <section className="panel-card data-panel">
      <div className="table-toolbar">
        <div><div className="eyebrow">CONTROLLED EXECUTION POLICY</div><div className="record-count">Provider write-admission readiness</div></div>
        <button className="button button-secondary" onClick={() => void loadWriteReadiness()} disabled={readinessLoading}>
          <RefreshCw size={15} /> {readinessLoading ? "Checking…" : "Refresh readiness"}
        </button>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Provider / entity</th><th>Read</th><th>Adapter</th><th>Schema</th><th>Tenant</th><th>Atomic concurrency</th><th>Execution</th><th>Write status</th></tr></thead>
        <tbody>{writeReadiness.map((item) => <tr key={`${item.provider}-${item.entity_type}`}>
          <td><strong>{item.provider}</strong><small className="table-subline">{item.entity_type}</small></td>
          <td><Status connected={item.read_supported} label={item.read_supported ? "Supported" : "Unavailable"} /></td>
          <td><Status connected={item.gates?.adapter_available} label={item.gates?.adapter_available ? "Ready" : "Missing"} /></td>
          <td><Status connected={item.gates?.schema_verified} label={item.gates?.schema_verified ? "Verified" : "Unverified"} /></td>
          <td><Status connected={item.gates?.tenant_qualified} label={item.gates?.tenant_qualified ? "Qualified" : "Pending"} /></td>
          <td><Status connected={item.gates?.atomic_concurrency_verified} label={item.gates?.atomic_concurrency_verified ? "Verified" : "Unverified"} /></td>
          <td><Status connected={item.gates?.execution_enabled} label={item.gates?.execution_enabled ? "Enabled" : "Disabled"} /></td>
          <td><Status connected={item.write_admitted} label={item.write_admitted ? "Admitted" : item.block_reason || "Blocked"} /></td>
        </tr>)}</tbody></table></div>
      <div className="connection-message">Read support does not imply write permission. All five independent gates must pass. The policy hash binds approval to the exact admission state; no provider is currently admitted for live writes.</div>
    </section>
  </>;

  const renderSemantic = () => {
    const selectedWorkspace = semanticWorkspaces.find((workspace) => workspace.id === semanticWorkspaceId);
    const canApprove = ["owner", "admin"].includes(selectedWorkspace?.role);
    const providerRules = semanticRules.filter((rule) => rule.provider === semanticProvider);
    const providerSchemas = semanticSchemas.filter((schema) => schema.provider === semanticProvider);
    const approvedCount = providerRules.filter((rule) => rule.approved).length;
    const pendingCount = providerRules.length - approvedCount;
    return <div className="semantic-workbench">
      <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">WORKSPACE SECURITY</div><h2>Connect your authorized workspace</h2></div>
          <ShieldCheck size={19} />
        </div>
        <div className="semantic-auth-grid">
          <label className="semantic-field semantic-token-field">
            <span>Externally issued access token</span>
            <input type="password" autoComplete="off" value={semanticToken}
              onChange={(event) => setSemanticToken(event.target.value)}
              placeholder="Paste workspace JWT access token" />
          </label>
          <button className="button button-primary semantic-load-button" onClick={() => void loadSemanticWorkspaces()} disabled={semanticBusy || !semanticToken.trim()}>
            <ShieldCheck size={15} /> Load workspaces
          </button>
          <label className="semantic-field">
            <span>Active workspace</span>
            <select value={semanticWorkspaceId} onChange={(event) => setSemanticWorkspaceId(event.target.value)}>
              <option value="">Select authorized workspace</option>
              {semanticWorkspaces.map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name} · {workspace.role}</option>)}
            </select>
          </label>
          <button className="button button-secondary semantic-load-button" onClick={() => void refreshSemanticData()} disabled={semanticBusy || !semanticWorkspaceId}>
            <RefreshCw size={15} /> Refresh workspace data
          </button>
        </div>
        <p className="muted-copy semantic-security-note">
          SyncCore verifies this token through its configured issuer, audience and signature. This dashboard does not create tokens.
          The token is kept only in this page's current memory and is not saved to browser storage.
        </p>
      </section>

      <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">SCHEMA SNAPSHOTS</div><h2>Review discovered provider schemas</h2></div>
          <FileSearch size={19} />
        </div>
        <div className="semantic-toolbar">
          <label className="semantic-field semantic-provider-field">
            <span>Provider key</span>
            <input value={semanticProvider} onChange={(event) => setSemanticProvider(event.target.value.trim().toLowerCase())}
              placeholder="e.g. generic_rest or an installed connector key" />
          </label>
        </div>
        <div className="semantic-metrics">
          <div><span>Concepts</span><strong>{semanticConcepts.length}</strong></div>
          <div><span>Provider rules</span><strong>{providerRules.length}</strong></div>
          <div><span>Approved rules</span><strong className="good-number">{approvedCount}</strong></div>
          <div><span>Pending review</span><strong className="warn-number">{pendingCount}</strong></div>
          <div><span>Schema snapshots</span><strong>{providerSchemas.length}</strong></div>
        </div>
        {providerSchemas.length > 0 ? <div className="semantic-schema-list">
          {providerSchemas.slice(0, 3).map((snapshot) => <article className="semantic-schema-card" key={snapshot.id}>
            <div className="semantic-schema-head">
              <div><strong>{snapshot.provider} · {snapshot.entity_type}</strong><small>{snapshot.schema_version} · {snapshot.schema_hash?.slice(0, 12)}</small></div>
              <span>{snapshot.field_count} fields · {snapshot.sample_count} samples</span>
            </div>
            <div className="table-scroll"><table><thead><tr><th>Observed field path</th><th>JSON types</th><th>Nullable</th></tr></thead>
              <tbody>{(snapshot.schema?.fields || []).slice(0, 30).map((field: AnyRecord) => <tr key={field.path}>
                <td><code>{field.path}</code></td><td>{(field.types || []).join(" | ")}</td><td>{field.nullable ? "Yes" : "No"}</td>
              </tr>)}</tbody></table></div>
          </article>)}
        </div> : <div className="empty-state semantic-empty"><FileSearch size={25} /><strong>No discovered schema yet</strong><span>Schema snapshots appear after a workspace connector completes schema discovery.</span></div>}
      </section>

      <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">DETERMINISTIC FIELD RULES</div><h2>Mapping review and approval</h2></div>
          <ArrowLeftRight size={19} />
        </div>
        {!semanticWorkspaceId ? <div className="empty-state semantic-empty"><strong>Workspace required</strong><span>Load a workspace before viewing or approving rules.</span></div> :
          providerRules.length === 0 ? <div className="empty-state semantic-empty"><strong>No rules registered</strong><span>Create or import mapping rules for this provider.</span></div> :
          <div className="table-scroll"><table><thead><tr><th>Source field</th><th>Canonical concept</th><th>Transformations</th><th>Version</th><th>Approval</th><th>Action</th></tr></thead>
            <tbody>{providerRules.map((rule) => <tr key={rule.id}>
              <td><strong>{rule.source_path}</strong><small className="table-subline">{rule.description || "No additional rule notes."}</small></td>
              <td><code>{rule.concept_id}</code></td>
              <td>{(rule.transforms || []).join(", ") || "None"}</td>
              <td>v{rule.version}</td>
              <td><Status connected={rule.approved} label={rule.approved ? "Approved" : rule.approval_status === "rejected" ? "Rejected" : "Pending review"} /></td>
              <td>{canApprove ? <div className="semantic-row-actions">
                {!rule.approved && <button className="button button-primary semantic-small-button" onClick={() => void setSemanticApproval(rule.id, true)} disabled={semanticBusy}>Approve</button>}
                {rule.approved && <button className="button button-secondary semantic-small-button" onClick={() => void setSemanticApproval(rule.id, false)} disabled={semanticBusy}>Revoke</button>}
              </div> : <span className="muted-copy">Owner/admin only</span>}</td>
            </tr>)}</tbody></table></div>}
        {canApprove && <div className="semantic-create-rule">
          <div className="eyebrow">CREATE A CUSTOM MAPPING</div>
          <div className="semantic-create-grid">
            <label className="semantic-field">
              <span>Source field path</span>
              <input value={semanticNewSourcePath} onChange={(event) => setSemanticNewSourcePath(event.target.value)}
                placeholder="e.g. variants.0.sku" />
            </label>
            <label className="semantic-field">
              <span>Canonical concept</span>
              <select value={semanticNewConceptId} onChange={(event) => setSemanticNewConceptId(event.target.value)}>
                <option value="">Select a semantic concept</option>
                {semanticConcepts.map((concept) => <option key={concept.concept_id} value={concept.concept_id}>{concept.concept_id} · {concept.label}</option>)}
              </select>
            </label>
            <label className="semantic-field">
              <span>Transformations (comma-separated)</span>
              <input value={semanticNewTransforms} onChange={(event) => setSemanticNewTransforms(event.target.value)}
                placeholder="trim, to_decimal" />
            </label>
            <label className="semantic-field">
              <span>Rule notes</span>
              <input value={semanticNewDescription} onChange={(event) => setSemanticNewDescription(event.target.value)}
                placeholder="Describe the business meaning and constraints" />
            </label>
          </div>
          <div className="semantic-create-footer">
            <small>New rules are always saved as pending. The engine supports exact dotted paths and numeric array indexes such as variants.0.sku.</small>
            <button className="button button-primary" onClick={() => void createSemanticRule()} disabled={semanticBusy || !semanticWorkspaceId}>
              <ArrowLeftRight size={14} /> Create pending rule
            </button>
          </div>
        </div>}
        <p className="muted-copy semantic-security-note">Only approved, exact-path rules are applied. Uncertain inventory and price semantics remain blocked until an authorized workspace owner or admin approves the rule.</p>
      </section>


      <section className="panel-card">
        <div className="section-heading compact"><div><div className="eyebrow">IMMUTABLE DECISION HISTORY</div><h2>Approval audit</h2></div><ShieldCheck size={19} /></div>
        {semanticAudit.length ? <div className="table-scroll"><table><thead><tr><th>Rule</th><th>Decision</th><th>Actor</th><th>Note</th><th>Date</th></tr></thead><tbody>
          {semanticAudit.map((item) => <tr key={item.id}><td><code>{item.mapping_rule_id?.slice(0, 8)}</code></td><td><Status connected={item.new_approved} label={item.action} /></td><td>{item.actor_id}</td><td>{item.note || "—"}</td><td>{fmt(item.created_at)}</td></tr>)}
        </tbody></table></div> : <div className="empty-state semantic-empty"><strong>No approval decisions yet</strong><span>Approvals and revocations will appear here with actor and timestamp.</span></div>}
      </section>
      {semanticBusy && <div className="semantic-busy"><LoaderCircle className="spin" size={15} /> Working with the semantic mapping API…</div>}
      {semanticMessage && <div className="alert semantic-message"><CheckCircle2 size={16} />{semanticMessage}</div>}
    </div>;
  };

  const renderHistory = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">PERSISTENT AUDIT HISTORY</div><div className="record-count">{runs.length} saved mapping previews</div></div><button className="button button-secondary" onClick={() => void loadHistory()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    {runs.length ? <div className="table-scroll"><table><thead><tr><th>Run</th><th>Data flow</th><th>Mode</th><th>Records</th><th>Status</th><th></th></tr></thead><tbody>{runs.map((run) => <tr key={run.id}><td><strong>{run.id.slice(0, 8)}</strong></td><td>{run.source_provider} → {run.target_provider}<small className="table-subline">{run.entity_type}</small></td><td>{run.mode}</td><td>{run.succeeded_records} / {run.total_records}</td><td><Status connected={run.status === "completed"} label={run.status} /></td><td><button className="text-button" onClick={() => void loadRunEvents(run)}>View events <ChevronRight size={14} /></button></td></tr>)}</tbody></table></div> : <div className="empty-state"><Activity size={26} /><strong>No saved previews yet</strong><span>Create a synchronization preview through a workspace connector to create the first audit record.</span></div>}
    {selectedRun && <div className="event-panel"><div className="section-heading compact"><div><div className="eyebrow">RUN EVENTS</div><h2>Run {selectedRun.id.slice(0, 8)}</h2></div><button className="icon-button" onClick={() => setSelectedRun(null)} aria-label="Close events"><XCircle size={17} /></button></div>{(selectedRun.events || []).map((event: AnyRecord) => <div className="event-row" key={event.id}><span className={event.severity === "warning" ? "event-severity warning" : "event-severity"} /><div><strong>{event.event_code}</strong><small>{event.message}</small></div></div>)}</div>}
  </section>;

  const renderEvents = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">RABBITMQ EVENT PIPELINE</div><div className="record-count">{eventSummary?.total_events ?? 0} persistent events recorded</div></div><div className="heading-actions"><button className="button button-secondary" onClick={() => void loadEvents()} disabled={loading}><RefreshCw size={15} /> Refresh</button><button className="button button-primary" onClick={() => void sendTestEvent(false)} disabled={loading}><Zap size={15} /> Send test event</button><button className="button button-secondary" onClick={() => void sendTestEvent(true)} disabled={loading}><AlertCircle size={15} /> Test failure / DLQ</button></div></div>
    <div className="mapping-banner"><ShieldCheck size={17} /><div><strong>Safe event-processing mode</strong><small>Workspace connectors normalize supported webhook and polling events. Destination writes remain governed by adapter permissions and execution gates.</small></div><span>RabbitMQ: {eventSummary?.broker || "checking"}</span></div>
    <div className="metric-grid">{["queued","processing","pipeline_processed","retrying","dead_letter","publish_failed"].map((key) => <Metric key={key} label={key.replaceAll("_", " ")} value={eventSummary?.counts?.[key] ?? 0} note="Persistent event records" icon={Activity} />)}<Metric label="outbox pending" value={eventSummary?.outbox_pending ?? 0} note="Durable deliveries awaiting confirmation" icon={Activity} /></div>
    <div className="table-scroll"><table><thead><tr><th>Event</th><th>Type</th><th>Source</th><th>Status</th><th>Attempts</th><th>Received</th><th>Action</th></tr></thead><tbody>{eventRows.map((event) => <tr key={event.id}><td><strong>{event.entity_id || event.event_key.slice(0, 8)}</strong><small className="table-subline">{event.event_key}</small>{event.last_error && <small className="table-subline">{event.last_error}</small>}</td><td>{event.event_type}</td><td>{event.source}</td><td>{event.status.replaceAll("_", " ")}</td><td>{event.attempts}</td><td>{fmt(event.received_at)}</td><td>{["dead_letter","publish_failed"].includes(event.status) ? <button className="text-button" onClick={() => void retryEvent(event.id)}>Retry after review <RefreshCw size={13} /></button> : "—"}</td></tr>)}</tbody></table></div>
    {!eventRows.length && <div className="empty-state"><Activity size={26} /><strong>No events yet</strong><span>Send a test event to verify RabbitMQ publishing and worker processing.</span></div>}
  </section>;

  return <div className="app-shell">
    <aside className="sidebar"><div className="brand-lockup"><div className="brand-mark"><Command size={19} /></div><div className="brand-name">NEXAFAB<span>SYNC<span className="brand-accent">CORE</span></span></div></div>
      <div className="workspace-switch"><div className="workspace-avatar">N</div><div><strong>NEXAFAB Workspace</strong><small>Multi-system integration workspace</small></div></div>
      <div className="nav-label">WORKSPACE</div><nav className="side-nav">{nav.map((item) => <button key={item.id} className={view === item.id ? "nav-item active" : "nav-item"} onClick={() => setView(item.id)}><span>{item.id === "overview" ? <Activity size={17} /> : item.id === "integrations" ? <Layers3 size={17} /> : item.id === "connections" ? <Link2 size={17} /> : item.id === "semantic" || item.id === "history" ? <FileSearch size={17} /> : <Zap size={17} />}</span><span>{item.label}</span></button>)}</nav>
      <div className="sidebar-bottom"><div className="environment-card"><div><span className="env-dot" />Development environment</div><small>Provider capabilities vary by installed adapter</small></div><div className="profile-row"><div className="profile-avatar">N</div><div><strong>NEXAFAB</strong><small>Product workspace</small></div></div></div>
    </aside>
    <main className="main-area"><header className="topbar"><div className="topbar-left"><span className="breadcrumb-muted">Workspace</span><ChevronRight size={14} /><span>{title}</span></div><div className="topbar-right"><span className="secure-label"><ShieldCheck size={14} /> Secure workspace</span><button className="icon-button" onClick={() => { void refreshStatus(); void loadConnectorCatalog(); }} aria-label="Refresh status and connector catalog"><RefreshCw size={16} /></button></div></header>
      <div className="content-area"><div className="page-heading"><div><div className="eyebrow">NEXAFAB SYNCCORE</div><h1>{title}</h1><p>{view === "connections" ? "Register workspace-specific provider accounts, manage encrypted credentials, verify access and browse read-only data." : view === "semantic" ? "Discover provider schemas, manage deterministic mappings and review workspace approvals." : view === "events" ? "Monitor durable webhook and event processing without enabling business writes." : "Monitor connector readiness, workspace data flows, event processing and synchronization across supported business systems."}</p></div><div className="heading-actions"><span className="last-sync">{lastChecked ? `Checked ${lastChecked.toLocaleTimeString()}` : "Awaiting first check"}</span><button className="button button-secondary" onClick={() => void refreshStatus()} disabled={loading}>{loading ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />} Refresh</button></div></div>
        {error && <div className="alert alert-error"><AlertCircle size={17} />{error}</div>}
        {view === "overview" && renderOverview()}
        {view === "integrations" && renderIntegrations()}
        {view === "connections" && <WorkspaceConnections />}
        {view === "history" && renderHistory()}
        {view === "events" && renderEvents()}
        <footer className="footer"><span>© 2026 NEXAFAB SyncCore</span><span>Business data, connected with confidence.</span><a href="https://www.nexafab.pk" target="_blank" rel="noreferrer">NEXAFAB <ExternalLink size={12} /></a></footer>
      </div>
    </main>
  </div>;
}