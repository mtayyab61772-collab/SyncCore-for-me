import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, ArrowLeftRight, CheckCircle2, LoaderCircle, Play, ShieldCheck } from "lucide-react";

type AnyRecord = Record<string, any>;
type Connection = {
  id: string;
  provider: string;
  display_name: string | null;
  external_account_id: string;
  status: string;
};

type Props = {
  workspaceId: string;
  token: string;
  connections: Connection[];
};

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";

// Keep this UI capability matrix aligned with
// app.services.provider_entity_capabilities.UNIVERSAL_SYNC_READ_MAP.
const providerEntities: Record<string, string[]> = {
  woocommerce: ["product", "sales_order"],
  erpnext: [
    "product", "contact", "company", "customer", "supplier", "address",
    "location", "warehouse", "inventory_balance", "sales_order",
    "purchase_order", "shipment", "invoice", "payment", "employee",
  ],
  hubspot: ["contact", "company"],
  salesforce: ["contact", "company"],
};

const entityLabels: Record<string, string> = {
  product: "Product",
  contact: "Contact",
  company: "Company",
  customer: "Customer",
  supplier: "Supplier",
  address: "Address",
  location: "Location",
  warehouse: "Warehouse",
  inventory_balance: "Inventory balance",
  sales_order: "Sales order",
  purchase_order: "Purchase order",
  shipment: "Shipment",
  invoice: "Invoice",
  payment: "Payment",
  employee: "Employee",
};

function connectionLabel(item: Connection | undefined) {
  if (!item) return "Select a connection";
  return item.display_name || item.external_account_id || item.provider;
}

function safeError(payload: AnyRecord, fallback: string) {
  return typeof payload?.detail === "string" ? payload.detail : fallback;
}

function buildExampleTargetSchema(provider: string, entityType: string) {
  const fieldsByEntity: Record<string, Record<string, { type: string; required?: boolean }>> = {
    contact: {
      email_id: { type: "email", required: true },
      first_name: { type: "string", required: true },
      last_name: { type: "string" },
    },
    company: {
      company_name: { type: "string", required: true },
      domain: { type: "string" },
    },
    product: {
      item_code: { type: "string" },
      item_name: { type: "string", required: true },
    },
    sales_order: {
      order_number: { type: "string", required: true },
      status: { type: "string" },
    },
    purchase_order: {
      order_number: { type: "string", required: true },
      status: { type: "string" },
    },
    invoice: {
      invoice_number: { type: "string", required: true },
      status: { type: "string" },
    },
  };
  const fields = fieldsByEntity[entityType] || { reference: { type: "string" } };
  return {
    contract_id: (provider || "target") + "." + entityType + ".operator-preview",
    version: "1.0.0",
    entity_type: entityType,
    fields,
    required_fields: Object.keys(fields).filter((key) => fields[key].required),
  };
}

export default function UniversalSyncPlanner({ workspaceId, token, connections }: Props) {
  const [sourceId, setSourceId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [entityType, setEntityType] = useState("product");
  const [limit, setLimit] = useState(25);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<AnyRecord | null>(null);
  const [safetyResult, setSafetyResult] = useState<AnyRecord | null>(null);
  const [targetSchemaText, setTargetSchemaText] = useState(
    JSON.stringify(buildExampleTargetSchema("erpnext", "contact"), null, 2),
  );
  const [history, setHistory] = useState<AnyRecord[]>([]);

  const eligible = useMemo(
    () => connections.filter((item) => item.status === "connected"),
    [connections],
  );
  const sourceOptions = useMemo(
    () => eligible.filter((item) => item.id !== targetId),
    [eligible, targetId],
  );
  const targetOptions = useMemo(
    () => eligible.filter((item) => item.id !== sourceId),
    [eligible, sourceId],
  );
  const source = eligible.find((item) => item.id === sourceId);
  const target = eligible.find((item) => item.id === targetId);
  const commonEntities = useMemo(() => {
    if (!source || !target) return [];
    const sourceEntities = providerEntities[source.provider] || [];
    const targetEntities = new Set(providerEntities[target.provider] || []);
    return sourceEntities.filter((entity) => targetEntities.has(entity));
  }, [source, target]);

  useEffect(() => {
    if (!commonEntities.includes(entityType)) {
      setEntityType(commonEntities[0] || "");
      setResult(null);
      setSafetyResult(null);
    }
  }, [commonEntities, entityType]);

  useEffect(() => {
    if (!target || !entityType) return;
    setTargetSchemaText(JSON.stringify(
      buildExampleTargetSchema(target.provider, entityType),
      null,
      2,
    ));
    setSafetyResult(null);
  }, [target?.provider, entityType]);

  const request = useCallback(async <T = AnyRecord,>(path: string, init?: RequestInit): Promise<T> => {
    const headers = new Headers(init?.headers);
    if (token.trim()) headers.set("Authorization", "Bearer " + token.trim());
    const response = await fetch(API_BASE + path, { ...init, headers });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(safeError(payload, "Request failed (" + response.status + ")."));
    }
    return payload as T;
  }, [token]);

  const loadHistory = useCallback(async () => {
    if (!workspaceId || !token.trim()) return;
    const data = await request<{ items: AnyRecord[] }>(
      "/api/v1/workspaces/" + workspaceId + "/sync/runs?limit=20",
    );
    setHistory(data.items || []);
  }, [request, workspaceId, token]);

  const createPlan = useCallback(async () => {
    if (!sourceId || !targetId || sourceId === targetId) {
      setError("Select different verified source and target connections.");
      return;
    }
    if (!commonEntities.includes(entityType)) {
      setError("The selected entity is not supported by both connections.");
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    setResult(null);
    setSafetyResult(null);
    try {
      const data = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/sync/plans",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_connection_id: sourceId,
            target_connection_id: targetId,
            entity_type: entityType,
            limit,
          }),
        },
      );
      setResult(data);
      await loadHistory();
      setMessage("Read-only plan completed. Identity matches are review candidates only; no external records were changed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to create the universal sync plan.");
      try { await loadHistory(); } catch { /* Keep the primary planning error visible. */ }
    } finally {
      setBusy(false);
    }
  }, [sourceId, targetId, commonEntities, entityType, limit, request, workspaceId, loadHistory]);

  const runUniversalSafetyCheck = useCallback(async () => {
    const runId = result?.run?.id;
    if (!runId || !target || !commonEntities.includes(entityType)) {
      setError("Create a supported universal sync plan before running safety checks.");
      return;
    }
    let targetSchema: AnyRecord;
    try {
      targetSchema = JSON.parse(targetSchemaText);
      if (!targetSchema || Array.isArray(targetSchema) || typeof targetSchema !== "object") {
        throw new Error("Target schema JSON must be an object.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Check the target schema JSON.");
      return;
    }
    setBusy(true);
    setError("");
    setMessage("");
    setSafetyResult(null);
    try {
      const data = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/sync/runs/" + runId + "/universal-safety-checks",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ limit, target_schema: targetSchema }),
        },
      );
      setSafetyResult(data);
      await loadHistory();
      setMessage("Universal safety fingerprints persisted. All operations remain blocked for review; no provider writes were attempted.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to run universal safety checks.");
    } finally {
      setBusy(false);
    }
  }, [result, target, commonEntities, entityType, targetSchemaText, limit, request, workspaceId, loadHistory]);

  const refreshHistory = useCallback(async () => {
    setBusy(true);
    setError("");
    try {
      await loadHistory();
      setMessage("Workspace sync history refreshed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to refresh sync history.");
    } finally {
      setBusy(false);
    }
  }, [loadHistory]);

  useEffect(() => {
    setHistory([]);
    if (!workspaceId || !token.trim()) return;
    void loadHistory().catch((e) => {
      setError(e instanceof Error ? e.message : "Unable to load workspace sync history.");
    });
  }, [workspaceId, token, loadHistory]);

  const plan = result?.plan;
  const run = result?.run;
  const summary = plan?.summary || run?.summary || {};
  const items = Array.isArray(plan?.items) ? plan.items : [];

  return (
    <section className="panel-card universal-sync-planner">
      <div className="section-heading compact">
        <div>
          <div className="eyebrow">UNIVERSAL READ-ONLY ORCHESTRATION</div>
          <h2>Universal sync planner</h2>
        </div>
        <ArrowLeftRight size={19} />
      </div>

      <div className="wc-readonly-note">
        <ShieldCheck size={15} />
        <span>Plan supported entity pairs across verified workspace connections. Mapping rules must be explicitly created and approved. Universal identity matches always require human review. No provider writes or automatic synchronization are performed.</span>
      </div>

      <div className="wc-form-grid universal-sync-form">
        <label className="semantic-field">
          <span>Source connection</span>
          <select value={sourceId} onChange={(event) => {
            setSourceId(event.target.value);
            setResult(null);
            setSafetyResult(null);
            setError("");
          }}>
            <option value="">Select source</option>
            {sourceOptions.map((item) => (
              <option key={item.id} value={item.id}>
                {connectionLabel(item)} · {item.provider}
              </option>
            ))}
          </select>
        </label>
        <label className="semantic-field">
          <span>Target connection</span>
          <select value={targetId} onChange={(event) => {
            setTargetId(event.target.value);
            setResult(null);
            setSafetyResult(null);
            setError("");
          }}>
            <option value="">Select target</option>
            {targetOptions.map((item) => (
              <option key={item.id} value={item.id}>
                {connectionLabel(item)} · {item.provider}
              </option>
            ))}
          </select>
        </label>
        <label className="semantic-field">
          <span>Canonical entity</span>
          <select value={entityType} onChange={(event) => {
            setEntityType(event.target.value);
            setResult(null);
            setSafetyResult(null);
          }} disabled={!commonEntities.length}>
            {commonEntities.length
              ? commonEntities.map((entity) => (
                  <option key={entity} value={entity}>{entityLabels[entity] || entity}</option>
                ))
              : <option value="">No shared read capability</option>}
          </select>
        </label>
        <label className="semantic-field">
          <span>Records per side (max 50)</span>
          <select value={limit} onChange={(event) => setLimit(Number(event.target.value))}>
            {[10, 25, 50].map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
      </div>

      {eligible.length < 2 && (
        <div className="wc-note">
          <AlertCircle size={15} />
          At least two successfully verified workspace connections are required.
        </div>
      )}
      {source && target && commonEntities.length === 0 && (
        <div className="wc-note">
          <AlertCircle size={15} />
          These providers have no shared canonical entity currently enabled for read-only planning.
        </div>
      )}
      {source && target && commonEntities.length > 0 && (
        <div className="wc-note">
          <CheckCircle2 size={15} />
          {commonEntities.length} shared entity type(s) are available for {source.provider} → {target.provider}.
          Create and approve source and target mapping rules before expecting usable canonical records.
        </div>
      )}

      <div className="wc-form-footer">
        <p className="muted-copy">Planning reads bounded samples from both providers and stores workspace-scoped run metadata and review events.</p>
        <button
          className="button button-primary"
          onClick={() => void createPlan()}
          disabled={busy || !sourceId || !targetId || !commonEntities.includes(entityType)}
        >
          {busy ? <LoaderCircle className="spin" size={15} /> : <Play size={15} />}
          Create read-only plan
        </button>
      </div>

      {plan && (
        <div className="wc-data-result universal-sync-result">
          <div className="wc-result-heading">
            <span><CheckCircle2 size={15} /> Plan result · {run?.status || plan.status}</span>
            <small>{plan.entity_type || entityType} · {plan.identity_policy}</small>
          </div>
          <div className="universal-sync-metrics">
            <div><span>Source records</span><strong>{summary.source_records ?? 0}</strong></div>
            <div><span>Target records</span><strong>{summary.target_records ?? 0}</strong></div>
            <div><span>Source mapped and ready</span><strong>{summary.source_ready_records ?? 0}</strong></div>
            <div><span>Target mapped and ready</span><strong>{summary.target_ready_records ?? 0}</strong></div>
            <div><span>Identity candidates</span><strong>{summary.identity_candidates_matched ?? summary.exact_sku_matches ?? 0}</strong></div>
            <div><span>Records requiring review</span><strong>{summary.records_needing_review ?? 0}</strong></div>
          </div>
          <div className="wc-readonly-note">
            <ShieldCheck size={15} />
            <span>{plan.notice || "Preview only. No provider writes were performed and execution remains disabled."}</span>
          </div>
          {items.length > 0 ? (
            <div className="universal-sync-items">
              {items.map((item: AnyRecord, index: number) => (
                <div className="universal-sync-item" key={String(item.source_record_id || index) + "-" + index}>
                  <div>
                    <strong>{item.source_label || item.source_record_id || "Source record " + (index + 1)}</strong>
                    <small>{item.identity_status?.replaceAll("_", " ") || "requires review"}</small>
                  </div>
                  <div className="universal-sync-arrow">→</div>
                  <div>
                    <strong>{item.target_label || item.target_record_id || "No target candidate"}</strong>
                    <small>{item.matched_by ? (Array.isArray(item.matched_by) ? item.matched_by.join(", ") : item.matched_by) : "No exact identity candidate"}</small>
                  </div>
                  <span className="status-label archived">Human review</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="empty-state wc-empty">
              <AlertCircle size={22} />
              <strong>No source records were returned</strong>
              <span>Check provider read permissions and the selected entity mapping.</span>
            </div>
          )}

          <div className="event-sync-subsection universal-safety-config">
            <div className="wc-result-heading">
              <span><ShieldCheck size={15} /> Snapshot-bound universal safety check</span>
            </div>
            <div className="wc-readonly-note">
              <ShieldCheck size={15} />
              <span>Supply the target field schema used by your approved destination mapping rules. The schema is an operator-provided staging contract, not live-provider verification. Every universal candidate remains blocked for human review; this action does not write data.</span>
            </div>
            <label className="semantic-field">
              <span>Target schema JSON · edit paths to match your destination rules</span>
              <textarea
                rows={9}
                value={targetSchemaText}
                onChange={(event) => setTargetSchemaText(event.target.value)}
                spellCheck={false}
              />
            </label>
            <div className="wc-form-footer">
              <p className="muted-copy">This refreshes both provider samples and persists source/target snapshots, mapping profile, target schema and staging-payload fingerprints to the workspace operation ledger.</p>
              <button
                className="button button-primary"
                onClick={() => void runUniversalSafetyCheck()}
                disabled={busy || !run?.id}
              >
                {busy ? <LoaderCircle className="spin" size={15} /> : <ShieldCheck size={15} />}
                Run universal safety checks
              </button>
            </div>
            {safetyResult && (
              <div className="wc-data-result universal-safety-result">
                <div className="wc-result-heading">
                  <span><AlertCircle size={15} /> Safety ledger · review only</span>
                  <small>{safetyResult.summary?.conflicts ?? 0} blocked candidate(s)</small>
                </div>
                <div className="universal-sync-metrics">
                  <div><span>Checked candidates</span><strong>{safetyResult.summary?.checked_candidates ?? 0}</strong></div>
                  <div><span>Conflicts</span><strong>{safetyResult.summary?.conflicts ?? 0}</strong></div>
                  <div><span>Execution enabled</span><strong>No</strong></div>
                  <div><span>Provider writes</span><strong>0</strong></div>
                </div>
                <div className="wc-readonly-note">
                  <ShieldCheck size={15} />
                  <span>{safetyResult.summary?.notice || "Snapshot fingerprints persisted. Universal provider writes remain disabled."}</span>
                </div>
                {(safetyResult.preview?.items || []).map((item: AnyRecord, index: number) => (
                  <div className="universal-sync-item" key={String(item.logical_operation_key || index)}>
                    <div>
                      <strong>{item.source_label || item.source_record_id || "Source record"}</strong>
                      <small>{item.identity_status?.replaceAll("_", " ") || "identity review required"}</small>
                    </div>
                    <div className="universal-sync-arrow">→</div>
                    <div>
                      <strong>{item.target_label || item.target_record_id || "No unique target"}</strong>
                      <small>{(item.conflict_codes || []).join(" · ")}</small>
                    </div>
                    <span className="status-label archived">Blocked</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      <div className="event-sync-subsection">
        <div className="wc-result-heading">
          <span><ShieldCheck size={15} /> Recent workspace sync plans</span>
          <button className="button button-secondary" onClick={() => void refreshHistory()} disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={14} /> : "Refresh"}
          </button>
        </div>
        {history.length ? (
          <div className="wc-connection-list">
            {history.map((item) => (
              <div className="wc-connection-item" key={item.id}>
                <span className="wc-provider-icon"><ArrowLeftRight size={17} /></span>
                <span className="wc-connection-copy">
                  <strong>{item.source_provider} → {item.target_provider}</strong>
                  <small>{entityLabels[item.entity_type] || item.entity_type} · {item.status} · {item.mode}</small>
                  <small>{item.source_records ?? 0} source / {item.target_records ?? 0} target · {item.records_needing_review ?? 0} require review</small>
                </span>
                <span className="status-label archived">{item.status?.replaceAll("_", " ")}</span>
              </div>
            ))}
          </div>
        ) : (
          <div className="empty-state wc-empty">
            <ArrowLeftRight size={22} />
            <strong>No workspace sync plans yet</strong>
            <span>Run a plan between two verified connections to create the first history entry.</span>
          </div>
        )}
      </div>

      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </section>
  );
}