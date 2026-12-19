import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, AlertCircle, ArrowLeftRight, Boxes, CheckCircle2, ChevronRight,
  Command, Database, ExternalLink, FileSearch, Layers3, Link2, LoaderCircle, Package,
  RefreshCw, ShieldCheck, ShoppingBag, Store, XCircle, Zap,
} from "lucide-react";
import WorkspaceConnections from "./WorkspaceConnections";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
type AnyRecord = Record<string, any>;
type View = "overview" | "integrations" | "connections" | "products" | "orders" | "inventory" | "sap" | "mapping" | "semantic" | "history" | "events";

const nav: { id: View; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "integrations", label: "Integrations" },
  { id: "connections", label: "Workspace connections" },
  { id: "products", label: "Shopify products" },
  { id: "orders", label: "Shopify orders" },
  { id: "inventory", label: "Shopify inventory" },
  { id: "sap", label: "SAP data" },
  { id: "mapping", label: "Product mapping" },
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
  const [shopStatus, setShopStatus] = useState<AnyRecord | null>(null);
  const [sapStatus, setSapStatus] = useState<AnyRecord | null>(null);
  const [integrations, setIntegrations] = useState<AnyRecord[]>([]);
  const [connectorCatalog, setConnectorCatalog] = useState<AnyRecord[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [products, setProducts] = useState<AnyRecord[]>([]);
  const [orders, setOrders] = useState<AnyRecord[]>([]);
  const [inventory, setInventory] = useState<AnyRecord[]>([]);
  const [sapProducts, setSapProducts] = useState<AnyRecord[]>([]);
  const [businessPartners, setBusinessPartners] = useState<AnyRecord[]>([]);
  const [salesOrders, setSalesOrders] = useState<AnyRecord[]>([]);
  const [sapMaterialStock, setSapMaterialStock] = useState<AnyRecord[]>([]);
  const [sapTab, setSapTab] = useState<"products" | "partners" | "orders" | "stock">("products");
  const [preview, setPreview] = useState<AnyRecord | null>(null);
  const [runs, setRuns] = useState<AnyRecord[]>([]);
  const [selectedRun, setSelectedRun] = useState<AnyRecord | null>(null);
  const [eventSummary, setEventSummary] = useState<AnyRecord | null>(null);
  const [eventRows, setEventRows] = useState<AnyRecord[]>([]);
  const [semanticToken, setSemanticToken] = useState("");
  const [semanticWorkspaces, setSemanticWorkspaces] = useState<AnyRecord[]>([]);
  const [semanticWorkspaceId, setSemanticWorkspaceId] = useState("");
  const [semanticProvider, setSemanticProvider] = useState<"shopify" | "sap_s4hana">("shopify");
  const [semanticConcepts, setSemanticConcepts] = useState<AnyRecord[]>([]);
  const [semanticSchemas, setSemanticSchemas] = useState<AnyRecord[]>([]);
  const [semanticRules, setSemanticRules] = useState<AnyRecord[]>([]);
  const [semanticAudit, setSemanticAudit] = useState<AnyRecord[]>([]);
  const [semanticPreview, setSemanticPreview] = useState<AnyRecord | null>(null);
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
      const [shop, sap, integrationData] = await Promise.all([
        api("/api/v1/shopify/status"), api("/api/v1/sap/status"), api("/api/v1/integrations"),
      ]);
      setShopStatus(shop); setSapStatus(sap); setIntegrations(integrationData.items || []);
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

  const loadShopify = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [p, o, i] = await Promise.all([
        api("/api/v1/shopify/products?first=100"),
        api("/api/v1/shopify/orders?first=50"),
        api("/api/v1/shopify/inventory?first=100"),
      ]);
      setProducts(p.items || []); setOrders(o.items || []); setInventory(i.locations || []);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to load Shopify data."); }
    finally { setLoading(false); }
  }, []);

  const loadSapData = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [p, b, o, stock] = await Promise.all([
        api("/api/v1/sap/products?top=50&include_details=true"),
        api("/api/v1/sap/business-partners?top=50&include_details=true"),
        api("/api/v1/sap/sales-orders?top=50&include_details=true"),
        api("/api/v1/sap/material-stock?top=50"),
      ]);
      setSapProducts(p.items || []); setBusinessPartners(b.items || []); setSalesOrders(o.items || []);
      setSapMaterialStock(stock.items || []);
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to read SAP sandbox data."); }
    finally { setLoading(false); }
  }, []);

  const loadPreview = useCallback(async (persist = false) => {
    setLoading(true); setError("");
    try {
      const result = persist
        ? await api("/api/v1/sync/previews/shopify-products-to-sap?max_products=1000", { method: "POST" })
        : await api("/api/v1/shopify/products/mapping-preview?max_products=1000");
      setPreview(result);
      if (persist) { const history = await api("/api/v1/sync/runs?limit=50"); setRuns(history.items || []); }
    } catch (e) { setError(e instanceof Error ? e.message : "Unable to create the SAP mapping preview."); }
    finally { setLoading(false); }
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

  const discoverSemanticSchema = useCallback(async () => {
    if (!semanticWorkspaceId) { setSemanticMessage("Select a workspace first."); return; }
    setSemanticBusy(true); setSemanticMessage("");
    const base = "/api/v1/workspaces/" + semanticWorkspaceId + "/semantic-mapping";
    try {
      const result = await semanticApi<{ snapshot: AnyRecord; notice: string }>(
        base + "/discover/" + semanticProvider, { method: "POST" },
      );
      setSemanticSchemas((previous) => [result.snapshot, ...previous.filter((item) => item.id !== result.snapshot.id)]);
      setSemanticMessage(result.notice);
      await refreshSemanticData();
    } catch (e) {
      setSemanticMessage(e instanceof Error ? e.message : "Schema discovery failed.");
    } finally { setSemanticBusy(false); }
  }, [semanticApi, semanticProvider, semanticWorkspaceId, refreshSemanticData]);

  const previewSemanticMapping = useCallback(async () => {
    if (!semanticWorkspaceId) { setSemanticMessage("Select a workspace first."); return; }
    setSemanticBusy(true); setSemanticMessage("");
    try {
      const result = await semanticApi<AnyRecord>(
        "/api/v1/workspaces/" + semanticWorkspaceId + "/semantic-mapping/preview/" + semanticProvider + "?limit=10",
        { method: "POST" },
      );
      setSemanticPreview(result);
      setSemanticMessage("Read-only mapping preview completed. No external records were changed.");
    } catch (e) {
      setSemanticMessage(e instanceof Error ? e.message : "Mapping preview failed.");
    } finally { setSemanticBusy(false); }
  }, [semanticApi, semanticProvider, semanticWorkspaceId]);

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

  useEffect(() => { void refreshStatus(); void loadShopify(); void loadSapData(); }, [refreshStatus, loadShopify, loadSapData]);
  useEffect(() => {
    if (view === "integrations" && connectorCatalog.length === 0) void loadConnectorCatalog();
    if (view === "mapping" && !preview) void loadPreview(false);
    if (view === "history") void loadHistory();
    if (view === "events") void loadEvents();
  }, [view, preview, connectorCatalog.length, loadConnectorCatalog, loadPreview, loadHistory, loadEvents]);

  const totalAvailable = useMemo(() => inventory.reduce((sum, location) =>
    sum + (location.inventory_levels || []).reduce((n: number, level: AnyRecord) => n + Number(level.available || 0), 0), 0), [inventory]);
  const title = nav.find((item) => item.id === view)?.label || "Overview";

  const renderIntegration = (item: AnyRecord) => {
    const connected = item.key === "shopify" ? Boolean(shopStatus?.connected)
      : item.key === "sap_s4hana" ? Boolean(sapStatus?.connected) : Boolean(item.connected);
    const Icon = item.key === "shopify" ? ShoppingBag : item.key === "sap_s4hana" ? Database : Boxes;
    return <article className="integration-card" key={item.key}>
      <div className="integration-card-top"><div className={`integration-brand ${item.key}`}><Icon size={21} /></div><Status connected={connected} /></div>
      <div className="integration-title-row"><div><h3>{item.name}</h3><p>{item.api}</p></div></div>
      <div className="integration-divider" />
      <div className="integration-card-bottom"><span>{connected ? "Connection verified" : item.configured ? "Configured · verification pending" : "Credentials not configured"}</span><ChevronRight size={16} /></div>
    </article>;
  };

  const renderOverview = () => <>
    <section className="welcome-panel"><div className="welcome-copy">
      <div className="welcome-kicker"><span /> SAP-FOCUSED INTEGRATION LAYER</div>
      <h2>Connect commerce.<br /><em>Integrate with SAP.</em></h2>
      <p>NEXAFAB SyncCore connects Shopify and business applications with SAP through controlled, traceable integration workflows.</p>
      <button className="button button-primary" onClick={() => setView("integrations")}>Explore integrations <ChevronRight size={16} /></button>
    </div><div className="welcome-visual" aria-hidden="true"><div className="orbit orbit-one" /><div className="orbit orbit-two" /><div className="orbit-core"><Command size={27} /></div><div className="orbit-node node-shop"><ShoppingBag size={19} /></div><div className="orbit-node node-erp"><Database size={19} /></div><div className="orbit-node node-stock"><Boxes size={19} /></div></div></section>
    <section className="metric-grid">
      <Metric label="Shopify products" value={products.length} note="Loaded from connected store" icon={Package} />
      <Metric label="SAP products" value={sapProducts.length} note="Sandbox sample records read" icon={Database} />
      <Metric label="SAP business partners" value={businessPartners.length} note="Sandbox sample records read" icon={Store} />
      <Metric label="Shopify available units" value={totalAvailable.toLocaleString()} note="Across Shopify locations" icon={Boxes} />
    </section>
    <section className="section-block"><div className="section-heading"><div><div className="eyebrow">CONNECTED SYSTEMS</div><h2>Integration health</h2></div><button className="text-button" onClick={() => setView("integrations")}>View all <ChevronRight size={15} /></button></div><div className="integration-grid">{integrations.map(renderIntegration)}</div></section>
    <section className="section-block bottom-grid">
      <div className="panel-card"><div className="section-heading compact"><div><div className="eyebrow">DATA MOVEMENT</div><h2>How SyncCore works</h2></div><Layers3 size={19} /></div><div className="flow-list">
        <div className="flow-step"><span className="flow-icon"><Store size={17} /></span><div><strong>Business platforms</strong><small>Shopify and other commerce sources</small></div></div>
        <div className="flow-line"><ArrowLeftRight size={14} /><span>Official APIs</span></div>
        <div className="flow-step main-flow"><span className="flow-icon"><Layers3 size={17} /></span><div><strong>SyncCore middleware</strong><small>Mapping · validation · audit · recovery</small></div></div>
        <div className="flow-line"><ArrowLeftRight size={14} /><span>Controlled data exchange</span></div>
        <div className="flow-step"><span className="flow-icon"><Database size={17} /></span><div><strong>SAP enterprise systems</strong><small>S/4HANA Cloud first · Business One to be validated</small></div></div>
      </div></div>
      <div className="panel-card"><div className="section-heading compact"><div><div className="eyebrow">CURRENT CAPABILITY</div><h2>Safe integration status</h2></div><ShieldCheck size={19} /></div><div className="capability-list">
        <div><span className="cap-icon"><CheckCircle2 size={16} /></span><div><strong>SAP sandbox connected</strong><small>Read-only OData access verified</small></div><CheckCircle2 size={15} /></div>
        <div><span className="cap-icon"><Activity size={16} /></span><div><strong>Auditable mapping previews</strong><small>Persistent run and event history</small></div><CheckCircle2 size={15} /></div>
        <div><span className="cap-icon"><ShieldCheck size={16} /></span><div><strong>Business writes disabled</strong><small>Production writes require authorized SAP access</small></div><ShieldCheck size={16} /></div>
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
      <div className="connection-message">The catalog separates working connectors from partial and planned integrations. Planned entries are not currently connectable; existing connectors have not yet been migrated to workspace-specific credentials.</div>
    </section>
    <section className="panel-card permission-panel"><div className="section-heading compact"><div><div className="eyebrow">SAP S/4HANA CLOUD SANDBOX</div><h2>Connection verification</h2></div><Status connected={Boolean(sapStatus?.connected)} /></div>
      <p className="muted-copy">{sapStatus?.message || "SAP connection has not been verified."}</p>
      <div className="connection-message">Mode: {sapStatus?.mode || "not verified"} · Sandbox: {String(Boolean(sapStatus?.sandbox))} · Writes supported: no</div>
      <button className="button button-secondary" onClick={() => void refreshStatus()} disabled={loading}><RefreshCw size={15} /> Verify again</button>
    </section>
  </>;

  const renderProducts = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">SHOPIFY ADMIN GRAPHQL</div><div className="record-count">{products.length} products loaded</div></div><button className="button button-secondary" onClick={() => void loadShopify()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    {loading ? <div className="loading-state"><LoaderCircle className="spin" />Loading Shopify products…</div> : <div className="table-scroll"><table><thead><tr><th>Product</th><th>Vendor</th><th>Variants</th><th>Total stock</th><th>Status</th><th>Updated</th></tr></thead><tbody>{products.map((p) => <tr key={p.external_id}><td><strong>{p.title}</strong><small className="table-subline">{p.external_id}</small></td><td>{p.vendor || "—"}</td><td>{p.variants?.length || 0}</td><td>{p.total_inventory ?? "—"}</td><td>{p.status || "—"}</td><td>{fmt(p.updated_at)}</td></tr>)}</tbody></table></div>}
  </section>;

  const renderOrders = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">SHOPIFY ORDERS</div><div className="record-count">{orders.length} recent orders</div></div><button className="button button-secondary" onClick={() => void loadShopify()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    <div className="table-scroll"><table><thead><tr><th>Order</th><th>Date</th><th>Financial status</th><th>Fulfillment</th><th>Total</th></tr></thead><tbody>{orders.map((o) => <tr key={o.external_id}><td><strong>{o.name}</strong><small className="table-subline">{o.external_id}</small></td><td>{fmt(o.created_at)}</td><td>{o.financial_status || "—"}</td><td>{o.fulfillment_status || "Unfulfilled"}</td><td>{o.total || "—"} {o.currency || ""}</td></tr>)}</tbody></table></div>
  </section>;

  const renderInventory = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">SHOPIFY INVENTORY</div><div className="record-count">{inventory.length} locations · {totalAvailable.toLocaleString()} available units</div></div><button className="button button-secondary" onClick={() => void loadShopify()} disabled={loading}><RefreshCw size={15} /> Refresh</button></div>
    <div className="location-grid">{inventory.map((location) => <article className="location-card" key={location.id}><div className="location-head"><span className="product-avatar"><Store size={17} /></span><div><strong>{location.name}</strong><small>{location.is_active ? "Active location" : "Inactive location"}</small></div><span className="location-count">{location.inventory_levels?.length || 0} items</span></div><div className="inventory-summary"><span>Available units</span><strong>{(location.inventory_levels || []).reduce((sum: number, item: AnyRecord) => sum + Number(item.available || 0), 0).toLocaleString()}</strong></div><div className="mini-stock-list">{(location.inventory_levels || []).slice(0, 10).map((item: AnyRecord, i: number) => <div key={item.inventory_item_id || i}><span>{item.sku || "Unassigned SKU"}</span><strong>{item.available ?? "—"}</strong></div>)}</div></article>)}</div>
  </section>;

  const renderSap = () => {
    const rows = sapTab === "stock"
      ? sapMaterialStock.flatMap((material) => {
          const positions = material.to_MatlStkInAcctMod?.results || [];
          return positions.length
            ? positions.map((position: AnyRecord) => ({ ...position, Material: material.Material, MaterialBaseUnit: position.MaterialBaseUnit || material.MaterialBaseUnit }))
            : [{ Material: material.Material, MaterialBaseUnit: material.MaterialBaseUnit }];
        })
      : sapTab === "products" ? sapProducts : sapTab === "partners" ? businessPartners : salesOrders;
    const idField = sapTab === "products" ? "Product" : sapTab === "partners" ? "BusinessPartner" : sapTab === "orders" ? "SalesOrder" : "Material";
    return <section className="panel-card data-panel">
      <div className="table-toolbar"><div><div className="eyebrow">SAP S/4HANA CLOUD · ODATA V2</div><div className="record-count">Read-only sandbox sample data</div></div><button className="button button-secondary" onClick={() => void loadSapData()} disabled={loading}><RefreshCw size={15} /> Refresh SAP data</button></div>
      <div className="heading-actions"><button className={sapTab === "products" ? "button button-primary" : "button button-secondary"} onClick={() => setSapTab("products")}>Products ({sapProducts.length})</button><button className={sapTab === "partners" ? "button button-primary" : "button button-secondary"} onClick={() => setSapTab("partners")}>Business partners ({businessPartners.length})</button><button className={sapTab === "orders" ? "button button-primary" : "button button-secondary"} onClick={() => setSapTab("orders")}>Sales orders ({salesOrders.length})</button><button className={sapTab === "stock" ? "button button-primary" : "button button-secondary"} onClick={() => setSapTab("stock")}>Material stock ({sapMaterialStock.length})</button></div>
      <div className="mapping-banner"><ShieldCheck size={17} /><div><strong>Read-only sandbox</strong><small>These are SAP-provided sample records. SyncCore has not created or modified them.</small></div></div>
      {loading ? <div className="loading-state"><LoaderCircle className="spin" />Reading SAP sample records…</div> : <div className="table-scroll"><table><thead>{sapTab === "stock" ? <tr><th>Material</th><th>Plant</th><th>Storage location</th><th>Stock quantity</th><th>Unit</th><th>Stock type</th></tr> : sapTab === "products" ? <tr><th>Product</th><th>Type</th><th>Product group</th><th>Descriptions</th><th>Plants</th><th>Units of measure</th></tr> : sapTab === "partners" ? <tr><th>Business partner</th><th>Category</th><th>Name</th><th>Addresses</th><th>Roles</th></tr> : <tr><th>Sales order</th><th>Type</th><th>Sold-to party</th><th>Items</th><th>Partners</th></tr>}</thead><tbody>{rows.map((row, i) => <tr key={sapTab === "stock" ? `${row.Material}-${row.Plant || ""}-${row.StorageLocation || ""}-${row.Batch || i}` : String(row[idField] || i)}>{sapTab === "stock" ? <><td><strong>{row.Material || "—"}</strong></td><td>{row.Plant || "—"}</td><td>{row.StorageLocation || "—"}</td><td>{row.MatlWrhsStkQtyInMatlBaseUnit ?? "—"}</td><td>{row.MaterialBaseUnit || "—"}</td><td>{row.InventoryStockType || "—"}</td></> : sapTab === "products" ? <><td><strong>{row.Product || "—"}</strong></td><td>{row.ProductType || "—"}</td><td>{row.ProductGroup || "—"}</td><td>{row.to_Description?.results?.length ?? 0}</td><td>{row.to_Plant?.results?.length ?? 0}</td><td>{row.to_ProductUnitsOfMeasure?.results?.length ?? 0}</td></> : sapTab === "partners" ? <><td><strong>{row.BusinessPartner || "—"}</strong></td><td>{row.BusinessPartnerCategory || "—"}</td><td>{row.BusinessPartnerFullName || row.OrganizationBPName1 || row.PersonFullName || row.BusinessPartnerName || "—"}</td><td>{row.to_BusinessPartnerAddress?.results?.length ?? 0}</td><td>{row.to_BusinessPartnerRole?.results?.length ?? 0}</td></> : <><td><strong>{row.SalesOrder || "—"}</strong></td><td>{row.SalesOrderType || "—"}</td><td>{row.SoldToParty || "—"}</td><td>{row.to_Item?.results?.length ?? 0}</td><td>{row.to_Partner?.results?.length ?? 0}</td></>}</tr>)}</tbody></table></div>}
      <div className="connection-message">SAP material stock is retrieved with its plant/storage-location breakdown. The shared sandbox returns up to 50 materials per collection. A customer's authorized SAP tenant and write-capable API access are separate setup steps.</div>
    </section>;
  };

  const renderMapping = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">SHOPIFY → SAP S/4HANA</div><div className="record-count">Read-only product mapping preview</div></div><div className="heading-actions"><button className="button button-secondary" onClick={() => void loadPreview(false)} disabled={loading}><RefreshCw size={15} /> Preview</button><button className="button button-primary" onClick={() => void loadPreview(true)} disabled={loading}><Activity size={15} /> Run & save preview</button></div></div>
    {!preview ? <div className="empty-state"><FileSearch size={26} /><strong>No preview loaded</strong><span>Run a read-only preview to compare Shopify products with SAP sandbox Product IDs.</span></div> : <>
      <div className="mapping-summary"><div><span>Shopify products reviewed</span><strong>{preview.summary?.products_reviewed ?? 0}</strong></div><div><span>Ready for review</span><strong className="good-number">{preview.summary?.ready_for_mapping ?? 0}</strong></div><div><span>Needs review</span><strong className="warn-number">{preview.summary?.needs_review ?? 0}</strong></div></div>
      <div className="mapping-banner"><ShieldCheck size={17} /><div><strong>SAP read-only preview · no writes</strong><small>Exact SAP Product ID matches only. SAP Product IDs are not automatically treated as Shopify SKUs.</small></div><span>{preview.target}</span></div>
      <div className="connection-message">{preview.sap_lookup?.message} Checked: {preview.sap_lookup?.records_checked ?? 0} SAP sample products. Exact matches: {preview.sap_lookup?.exact_identifier_matches ?? 0}.</div>
      <div className="table-scroll"><table><thead><tr><th>Shopify product</th><th>SKU / external key</th><th>SAP match</th><th>Action</th><th>Review</th></tr></thead><tbody>{(preview.items || []).map((item: AnyRecord) => item.variants.map((v: AnyRecord, i: number) => <tr key={v.external_variant_id || i}><td><strong>{item.title}</strong><small className="table-subline">{item.source_record_id}</small></td><td>{v.sku || v.external_key || "Missing"}</td><td>{v.sap_product_match ? <><strong>{v.sap_product_match.product_id}</strong><small className="table-subline">Exact SAP Product ID</small></> : "No exact identifier match"}</td><td>{v.proposed_action === "link_candidate_review" ? "Candidate · review" : "Mapping required"}</td><td><Status connected={item.mapping_status === "ready"} label={item.mapping_status} />{item.issues?.map((issue: AnyRecord, j: number) => <small className="table-subline" key={j}>{issue.code}: {issue.message}</small>)}</td></tr>))}</tbody></table></div>
      <div className="mapping-footer"><span>{preview.notice} {preview.run_id ? `Audit run: ${preview.run_id}` : ""}</span></div>
    </>}
    <section className="transfer-panel"><div className="transfer-panel-heading"><div><div className="eyebrow">WRITE CAPABILITY</div><h3>SAP synchronization is not enabled</h3><p>The shared SAP sandbox is read-only. Controlled writes require a customer-authorized SAP tenant, verified API permissions and SAP-specific field mapping.</p></div><Status connected={false} label="Writes locked" /></div><div className="transfer-locked"><ShieldCheck size={16} /><span>No SAP or Shopify business records can be created, updated or deleted from this environment.</span></div></section>
  </section>;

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
          <div><div className="eyebrow">READ-ONLY SCHEMA DISCOVERY</div><h2>Inspect connected provider data</h2></div>
          <FileSearch size={19} />
        </div>
        <div className="semantic-toolbar">
          <label className="semantic-field semantic-provider-field">
            <span>Provider</span>
            <select value={semanticProvider} onChange={(event) => setSemanticProvider(event.target.value as "shopify" | "sap_s4hana")}>
              <option value="shopify">Shopify</option>
              <option value="sap_s4hana">SAP S/4HANA</option>
            </select>
          </label>
          <button className="button button-primary" onClick={() => void discoverSemanticSchema()} disabled={semanticBusy || !semanticWorkspaceId}>
            <FileSearch size={15} /> Discover schema
          </button>
          <button className="button button-secondary" onClick={() => void previewSemanticMapping()} disabled={semanticBusy || !semanticWorkspaceId}>
            <Activity size={15} /> Preview mapping
          </button>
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
        </div> : <div className="empty-state semantic-empty"><FileSearch size={25} /><strong>No discovered schema yet</strong><span>Choose Shopify or SAP and run read-only discovery. Sample values are not stored in the schema snapshot.</span></div>}
      </section>

      <section className="panel-card">
        <div className="section-heading compact">
          <div><div className="eyebrow">DETERMINISTIC FIELD RULES</div><h2>Mapping review and approval</h2></div>
          <ArrowLeftRight size={19} />
        </div>
        {!semanticWorkspaceId ? <div className="empty-state semantic-empty"><strong>Workspace required</strong><span>Load a workspace before viewing or approving rules.</span></div> :
          providerRules.length === 0 ? <div className="empty-state semantic-empty"><strong>No rules registered</strong><span>Discover this provider's schema to initialize its curated mapping rules.</span></div> :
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

      {semanticPreview && <section className="panel-card">
        <div className="section-heading compact"><div><div className="eyebrow">LIVE CONNECTOR SAMPLE</div><h2>Canonical mapping preview</h2></div><Activity size={19} /></div>
        <div className="semantic-metrics">
          <div><span>Records reviewed</span><strong>{semanticPreview.summary?.records_reviewed ?? 0}</strong></div>
          <div><span>Ready</span><strong className="good-number">{semanticPreview.summary?.ready ?? 0}</strong></div>
          <div><span>Needs review</span><strong className="warn-number">{semanticPreview.summary?.needs_review ?? 0}</strong></div>
          <div><span>Invalid</span><strong>{semanticPreview.summary?.invalid ?? 0}</strong></div>
        </div>
        <div className="mapping-banner"><ShieldCheck size={17} /><div><strong>Read-only preview · zero writes</strong><small>{semanticPreview.notice}</small></div><span>{semanticPreview.provider}</span></div>
        {(semanticPreview.items || []).map((item: AnyRecord, index: number) => <article className="semantic-preview-card" key={item.canonical?.source?.record_id || index}>
          <div className="semantic-preview-head"><strong>{item.canonical?.product?.name || item.canonical?.source?.record_id || "Unidentified record"}</strong><Status connected={item.status === "ready"} label={item.status} /></div>
          <pre>{JSON.stringify(item.canonical, null, 2)}</pre>
          {(item.issues || []).map((issue: AnyRecord, issueIndex: number) => <div className="semantic-issue" key={issueIndex}><AlertCircle size={13} /><span>{issue.code}: {issue.message}</span></div>)}
        </article>)}
      </section>}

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
    {runs.length ? <div className="table-scroll"><table><thead><tr><th>Run</th><th>Data flow</th><th>Mode</th><th>Records</th><th>Status</th><th></th></tr></thead><tbody>{runs.map((run) => <tr key={run.id}><td><strong>{run.id.slice(0, 8)}</strong></td><td>{run.source_provider} → {run.target_provider}<small className="table-subline">{run.entity_type}</small></td><td>{run.mode}</td><td>{run.succeeded_records} / {run.total_records}</td><td><Status connected={run.status === "completed"} label={run.status} /></td><td><button className="text-button" onClick={() => void loadRunEvents(run)}>View events <ChevronRight size={14} /></button></td></tr>)}</tbody></table></div> : <div className="empty-state"><Activity size={26} /><strong>No saved previews yet</strong><span>Run & save a SAP product mapping preview to create the first audit record.</span></div>}
    {selectedRun && <div className="event-panel"><div className="section-heading compact"><div><div className="eyebrow">RUN EVENTS</div><h2>Run {selectedRun.id.slice(0, 8)}</h2></div><button className="icon-button" onClick={() => setSelectedRun(null)} aria-label="Close events"><XCircle size={17} /></button></div>{(selectedRun.events || []).map((event: AnyRecord) => <div className="event-row" key={event.id}><span className={event.severity === "warning" ? "event-severity warning" : "event-severity"} /><div><strong>{event.event_code}</strong><small>{event.message}</small></div></div>)}</div>}
  </section>;

  const renderEvents = () => <section className="panel-card data-panel">
    <div className="table-toolbar"><div><div className="eyebrow">RABBITMQ EVENT PIPELINE</div><div className="record-count">{eventSummary?.total_events ?? 0} persistent events recorded</div></div><div className="heading-actions"><button className="button button-secondary" onClick={() => void loadEvents()} disabled={loading}><RefreshCw size={15} /> Refresh</button><button className="button button-primary" onClick={() => void sendTestEvent(false)} disabled={loading}><Zap size={15} /> Send test event</button><button className="button button-secondary" onClick={() => void sendTestEvent(true)} disabled={loading}><AlertCircle size={15} /> Test failure / DLQ</button></div></div>
    <div className="mapping-banner"><ShieldCheck size={17} /><div><strong>Safe event-processing mode</strong><small>Shopify webhook events are retained; SAP business writes remain disabled.</small></div><span>RabbitMQ: {eventSummary?.broker || "checking"}</span></div>
    <div className="metric-grid">{["queued","processing","pipeline_processed","awaiting_sap_write_enablement","retrying","dead_letter","publish_failed"].map((key) => <Metric key={key} label={key.replaceAll("_", " ")} value={eventSummary?.counts?.[key] ?? 0} note="Persistent event records" icon={Activity} />)}</div>
    <div className="table-scroll"><table><thead><tr><th>Event</th><th>Type</th><th>Source</th><th>Status</th><th>Attempts</th><th>Received</th><th>Action</th></tr></thead><tbody>{eventRows.map((event) => <tr key={event.id}><td><strong>{event.entity_id || event.event_key.slice(0, 8)}</strong><small className="table-subline">{event.event_key}</small>{event.last_error && <small className="table-subline">{event.last_error}</small>}</td><td>{event.event_type}</td><td>{event.source}</td><td>{event.status.replaceAll("_", " ")}</td><td>{event.attempts}</td><td>{fmt(event.received_at)}</td><td>{["dead_letter","publish_failed","awaiting_sap_write_enablement"].includes(event.status) && ["test","shopify"].includes(event.source) ? <button className="text-button" onClick={() => void retryEvent(event.id)}>Retry after review <RefreshCw size={13} /></button> : "—"}</td></tr>)}</tbody></table></div>
    {!eventRows.length && <div className="empty-state"><Activity size={26} /><strong>No events yet</strong><span>Send a test event to verify RabbitMQ publishing and worker processing.</span></div>}
  </section>;

  return <div className="app-shell">
    <aside className="sidebar"><div className="brand-lockup"><div className="brand-mark"><Command size={19} /></div><div className="brand-name">NEXAFAB<span>SYNC<span className="brand-accent">CORE</span></span></div></div>
      <div className="workspace-switch"><div className="workspace-avatar">N</div><div><strong>NEXAFAB Workspace</strong><small>SAP integration environment</small></div></div>
      <div className="nav-label">WORKSPACE</div><nav className="side-nav">{nav.map((item) => <button key={item.id} className={view === item.id ? "nav-item active" : "nav-item"} onClick={() => setView(item.id)}><span>{item.id === "overview" ? <Activity size={17} /> : item.id === "integrations" ? <Layers3 size={17} /> : item.id === "connections" ? <Link2 size={17} /> : item.id === "products" ? <Package size={17} /> : item.id === "orders" ? <ShoppingBag size={17} /> : item.id === "inventory" ? <Boxes size={17} /> : item.id === "sap" ? <Database size={17} /> : item.id === "mapping" ? <ArrowLeftRight size={17} /> : item.id === "semantic" ? <FileSearch size={17} /> : item.id === "history" ? <FileSearch size={17} /> : <Zap size={17} />}</span><span>{item.label}</span>{item.id === "integrations" && sapStatus?.connected && <i className="nav-live-dot" />}</button>)}</nav>
      <div className="sidebar-bottom"><div className="environment-card"><div><span className="env-dot" />Development environment</div><small>SAP sandbox · read-only access</small></div><div className="profile-row"><div className="profile-avatar">N</div><div><strong>NEXAFAB</strong><small>Product workspace</small></div></div></div>
    </aside>
    <main className="main-area"><header className="topbar"><div className="topbar-left"><span className="breadcrumb-muted">Workspace</span><ChevronRight size={14} /><span>{title}</span></div><div className="topbar-right"><span className="secure-label"><ShieldCheck size={14} /> Secure workspace</span><button className="icon-button" onClick={() => { void refreshStatus(); void loadShopify(); void loadSapData(); }} aria-label="Refresh all"><RefreshCw size={16} /></button></div></header>
      <div className="content-area"><div className="page-heading"><div><div className="eyebrow">NEXAFAB SYNCCORE</div><h1>{title}</h1><p>{view === "connections" ? "Register workspace-specific provider accounts, manage encrypted credentials, verify access and browse read-only data." : view === "mapping" ? "Review Shopify product identifiers against SAP sample data without changing either system." : view === "semantic" ? "Discover provider schemas, manage deterministic mappings and review workspace approvals." : view === "sap" ? "Inspect read-only SAP S/4HANA Cloud sandbox records." : view === "events" ? "Monitor durable webhook and event processing without enabling business writes." : "Monitor your connected commerce and enterprise systems."}</p></div><div className="heading-actions"><span className="last-sync">{lastChecked ? `Checked ${lastChecked.toLocaleTimeString()}` : "Awaiting first check"}</span><button className="button button-secondary" onClick={() => void refreshStatus()} disabled={loading}>{loading ? <LoaderCircle className="spin" size={15} /> : <RefreshCw size={15} />} Refresh</button></div></div>
        {error && <div className="alert alert-error"><AlertCircle size={17} />{error}</div>}
        {view === "overview" && renderOverview()}
        {view === "integrations" && renderIntegrations()}
        {view === "connections" && <WorkspaceConnections />}
        {view === "products" && renderProducts()}
        {view === "orders" && renderOrders()}
        {view === "inventory" && renderInventory()}
        {view === "sap" && renderSap()}
        {view === "mapping" && renderMapping()}
        {view === "history" && renderHistory()}
        {view === "events" && renderEvents()}
        <footer className="footer"><span>© 2026 NEXAFAB SyncCore</span><span>Business data, connected with confidence.</span><a href="https://www.nexafab.pk" target="_blank" rel="noreferrer">NEXAFAB <ExternalLink size={12} /></a></footer>
      </div>
    </main>
  </div>;
}