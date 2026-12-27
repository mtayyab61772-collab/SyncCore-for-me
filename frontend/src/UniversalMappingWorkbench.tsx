import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, Code2, LoaderCircle, Plus, RefreshCw, ShieldCheck, WandSparkles } from "lucide-react";

type AnyRecord = Record<string, any>;
type EntityField = {
  name: string;
  concept_id: string;
  target_path: string;
  data_type: string;
  required: boolean;
  description: string;
  identity_candidate: boolean;
  sensitive: boolean;
};
type EntityDefinition = {
  entity_type: string;
  label: string;
  description: string;
  schema_version: string;
  required_fields: string[];
  identity_candidates: string[];
  identity_policy: string;
  fields: EntityField[];
};
type MappingRule = {
  id: string;
  entity_type: string;
  provider: string;
  source_path: string;
  concept_id: string;
  transforms: string[];
  approved: boolean;
  approval_status: string;
  version: number;
  description: string;
  created_by: string;
};

type Props = {
  workspaceId: string;
  token: string;
  canManage: boolean;
};

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
const TRANSFORMS = ["trim", "normalize_whitespace", "uppercase", "lowercase", "to_decimal", "to_integer"];

function errorText(payload: AnyRecord, fallback: string) {
  return typeof payload?.detail === "string" ? payload.detail : fallback;
}

export default function UniversalMappingWorkbench({ workspaceId, token, canManage }: Props) {
  const [catalog, setCatalog] = useState<EntityDefinition[]>([]);
  const [entityType, setEntityType] = useState("contact");
  const [provider, setProvider] = useState("generic_rest");
  const [sourceRecordId, setSourceRecordId] = useState("");
  const [sourceRecord, setSourceRecord] = useState(JSON.stringify({
    FirstName: "Ada",
    LastName: "Lovelace",
    Email: "ADA@EXAMPLE.COM",
    Title: "Mathematician",
  }, null, 2));
  const [rules, setRules] = useState<MappingRule[]>([]);
  const [sourcePath, setSourcePath] = useState("");
  const [conceptId, setConceptId] = useState("");
  const [transform, setTransform] = useState("trim");
  const [description, setDescription] = useState("");
  const [result, setResult] = useState<AnyRecord | null>(null);
  const [schemaResult, setSchemaResult] = useState<AnyRecord | null>(null);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const selectedEntity = useMemo(
    () => catalog.find((item) => item.entity_type === entityType) || null,
    [catalog, entityType],
  );
  const fields = selectedEntity?.fields || [];

  const request = useCallback(async <T = AnyRecord,>(path: string, init?: RequestInit): Promise<T> => {
    const headers = new Headers(init?.headers);
    headers.set("Authorization", "Bearer " + token.trim());
    const response = await fetch(API_BASE + path, { ...init, headers });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorText(payload, "Request failed (" + response.status + ")."));
    return payload as T;
  }, [token]);

  const loadCatalog = useCallback(async () => {
    const data = await request<{ items: EntityDefinition[] }>(
      "/api/v1/workspaces/" + workspaceId + "/universal-mapping/catalog",
    );
    setCatalog(data.items || []);
    if (data.items?.length && !data.items.some((item) => item.entity_type === entityType)) {
      setEntityType(data.items.find((item) => item.entity_type === "contact")?.entity_type || data.items[0].entity_type);
    }
  }, [request, workspaceId, entityType]);

  const loadRules = useCallback(async () => {
    if (!workspaceId || !provider.trim() || !entityType) return;
    const data = await request<{ items: MappingRule[] }>(
      "/api/v1/workspaces/" + workspaceId + "/semantic-mapping/rules?provider="
        + encodeURIComponent(provider.trim().toLowerCase())
        + "&entity_type=" + encodeURIComponent(entityType),
    );
    setRules(data.items || []);
  }, [request, workspaceId, provider, entityType]);

  useEffect(() => {
    if (!workspaceId || !token.trim()) return;
    setCatalog([]);
    setRules([]);
    setResult(null);
    setError("");
    void loadCatalog().catch((e) => setError(e instanceof Error ? e.message : "Unable to load canonical catalog."));
  }, [workspaceId, token, loadCatalog]);

  useEffect(() => {
    if (!workspaceId || !token.trim() || !provider.trim() || !entityType) return;
    setRules([]);
    void loadRules().catch((e) => setError(e instanceof Error ? e.message : "Unable to load mapping rules."));
  }, [workspaceId, token, provider, entityType, loadRules]);

  useEffect(() => {
    if (fields.length && !fields.some((field) => field.concept_id === conceptId)) {
      setConceptId(fields[0].concept_id);
    }
  }, [fields, conceptId]);

  const createRule = useCallback(async () => {
    if (!canManage || !sourcePath.trim() || !conceptId || !provider.trim()) return;
    setBusy("create-rule");
    setError("");
    setMessage("");
    try {
      const body: AnyRecord = {
        entity_type: entityType,
        source_path: sourcePath.trim(),
        concept_id: conceptId,
        transforms: transform === "none" ? [] : [transform],
        description: description.trim(),
      };
      const created = await request<MappingRule>(
        "/api/v1/workspaces/" + workspaceId + "/semantic-mapping/rules?provider="
          + encodeURIComponent(provider.trim().toLowerCase()),
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
      );
      setSourcePath("");
      setDescription("");
      await loadRules();
      setMessage("Mapping rule created as pending. An owner/admin must approve it before it is applied.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to create mapping rule.");
    } finally {
      setBusy("");
    }
  }, [canManage, sourcePath, conceptId, provider, entityType, transform, description, request, workspaceId, loadRules]);

  const approveRule = useCallback(async (ruleId: string) => {
    if (!canManage) return;
    setBusy("approve-" + ruleId);
    setError("");
    setMessage("");
    try {
      await request(
        "/api/v1/workspaces/" + workspaceId + "/semantic-mapping/rules/" + ruleId + "/approval",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approved: true, note: "Reviewed in universal mapping workbench." }),
        },
      );
      await loadRules();
      setMessage("Mapping rule approved and available for deterministic previews.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to approve mapping rule.");
    } finally {
      setBusy("");
    }
  }, [canManage, request, workspaceId, loadRules]);

  const discoverSchema = useCallback(async () => {
    let record: AnyRecord;
    try {
      record = JSON.parse(sourceRecord);
      if (!record || Array.isArray(record) || typeof record !== "object") {
        throw new Error("The source record must be a JSON object.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "The source record JSON is invalid.");
      return;
    }
    setBusy("discover");
    setError("");
    setMessage("");
    try {
      const data = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/universal-mapping/discover/"
          + encodeURIComponent(provider.trim().toLowerCase()) + "/" + encodeURIComponent(entityType),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ records: [record] }),
        },
      );
      setSchemaResult(data.snapshot);
      setMessage("Observed schema saved. Sample record values were not persisted.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to discover source schema.");
    } finally {
      setBusy("");
    }
  }, [sourceRecord, provider, request, workspaceId, entityType]);

  const preview = useCallback(async () => {
    if (!provider.trim()) {
      setError("Enter a normalized provider key.");
      return;
    }
    let record: AnyRecord;
    try {
      record = JSON.parse(sourceRecord);
      if (!record || Array.isArray(record) || typeof record !== "object") {
        throw new Error("The source record must be a JSON object.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "The source record JSON is invalid.");
      return;
    }
    setBusy("preview");
    setError("");
    setMessage("");
    setResult(null);
    try {
      const data = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/universal-mapping/preview/"
          + encodeURIComponent(provider.trim().toLowerCase()) + "/" + encodeURIComponent(entityType),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source_record: record, source_record_id: sourceRecordId.trim() || null }),
        },
      );
      setResult(data);
      setMessage("Canonical mapping preview completed. No source or destination system was changed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to create canonical preview.");
    } finally {
      setBusy("");
    }
  }, [provider, sourceRecord, sourceRecordId, request, workspaceId, entityType]);

  return (
    <section className="panel-card universal-map-panel">
      <div className="section-heading compact">
        <div><div className="eyebrow">PROVIDER-NEUTRAL CANONICAL MODEL</div><h2>Universal entity mapping</h2></div>
        <WandSparkles size={19} />
      </div>
      <div className="wc-readonly-note">
        <ShieldCheck size={15} />
        <span>One canonical contract can receive fields from different CRM, ERP, ecommerce and logistics providers. Only explicit approved rules are applied—no AI or fuzzy matching is used. Identity candidates are always human-reviewed.</span>
      </div>

      <div className="wc-form-grid">
        <label className="semantic-field">
          <span>Provider key</span>
          <input value={provider} onChange={(event) => setProvider(event.target.value)} placeholder="example_crm" />
        </label>
        <label className="semantic-field">
          <span>Canonical entity</span>
          <select value={entityType} onChange={(event) => { setEntityType(event.target.value); setResult(null); }}>
            {catalog.map((item) => <option key={item.entity_type} value={item.entity_type}>{item.label} · {item.entity_type}</option>)}
          </select>
        </label>
      </div>

      {selectedEntity && <div className="universal-entity-summary">
        <div><strong>{selectedEntity.label} v{selectedEntity.schema_version}</strong><span>{selectedEntity.description}</span></div>
        <small>Required fields: {selectedEntity.required_fields.length ? selectedEntity.required_fields.join(", ") : "none"} · Identity candidates: {selectedEntity.identity_candidates.length ? selectedEntity.identity_candidates.join(", ") : "none"}</small>
      </div>}

      <div className="universal-map-grid">
        <div className="universal-map-column">
          <div className="wc-result-heading"><span><Code2 size={15} /> Provider record sample</span></div>
          <label className="semantic-field">
            <span>Source record ID (optional)</span>
            <input value={sourceRecordId} onChange={(event) => setSourceRecordId(event.target.value)} placeholder="external-record-123" />
          </label>
          <label className="semantic-field">
            <span>Source JSON</span>
            <textarea rows={10} value={sourceRecord} onChange={(event) => setSourceRecord(event.target.value)} spellCheck={false} />
          </label>
          <div className="wc-control-actions">
            <button className="button button-primary" onClick={() => void preview()} disabled={busy !== "" || catalog.length === 0}>
              {busy === "preview" ? <LoaderCircle className="spin" size={15} /> : <WandSparkles size={15} />} Preview canonical mapping
            </button>
            <button className="button button-secondary" onClick={() => void discoverSchema()} disabled={busy !== "" || catalog.length === 0}>
              {busy === "discover" ? <LoaderCircle className="spin" size={15} /> : <Code2 size={15} />} Discover source fields
            </button>
          </div>
        </div>

        <div className="universal-map-column">
          <div className="wc-result-heading"><span><Plus size={15} /> Add explicit mapping rule</span></div>
          <label className="semantic-field">
            <span>Provider source path</span>
            <input value={sourcePath} onChange={(event) => setSourcePath(event.target.value)} placeholder="FirstName or contact.firstName" />
          </label>
          <label className="semantic-field">
            <span>Canonical concept</span>
            <select value={conceptId} onChange={(event) => setConceptId(event.target.value)}>
              {fields.map((field) => <option key={field.concept_id} value={field.concept_id}>{field.name} · {field.data_type}{field.required ? " · required" : ""}</option>)}
            </select>
          </label>
          <label className="semantic-field">
            <span>Deterministic transformation</span>
            <select value={transform} onChange={(event) => setTransform(event.target.value)}>
              <option value="none">No transformation</option>
              {TRANSFORMS.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          </label>
          <label className="semantic-field">
            <span>Description (optional)</span>
            <input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Explain this provider field's meaning" />
          </label>
          <button className="button button-secondary" onClick={() => void createRule()} disabled={!canManage || busy !== "" || !sourcePath.trim() || !conceptId || !provider.trim()}>
            {busy === "create-rule" ? <LoaderCircle className="spin" size={15} /> : <Plus size={15} />} Create pending rule
          </button>
          {!canManage && <small className="muted-copy">Workspace owner/admin permission is required to add or approve rules.</small>}
        </div>
      </div>

      <div className="event-sync-subsection">
        <div className="wc-result-heading">
          <span><ShieldCheck size={15} /> Mapping rules · {rules.length}</span>
          <button className="button button-secondary" onClick={() => void loadRules()} disabled={busy !== ""}>
            <RefreshCw size={14} /> Refresh rules
          </button>
        </div>
        {rules.length ? <div className="wc-connection-list">
          {rules.map((rule) => (
            <div className="wc-connection-item" key={rule.id}>
              <span className="wc-provider-icon"><Code2 size={17} /></span>
              <span className="wc-connection-copy">
                <strong>{rule.source_path} → {rule.concept_id}</strong>
                <small>{rule.transforms.length ? rule.transforms.join(" → ") : "no transformation"} · v{rule.version} · {rule.approval_status}</small>
              </span>
              {rule.approved
                ? <span className="status-label active">approved</span>
                : <button className="button button-secondary" onClick={() => void approveRule(rule.id)} disabled={!canManage || busy !== "" || rule.approval_status === "rejected"}>
                    {busy === "approve-" + rule.id ? <LoaderCircle className="spin" size={14} /> : <ShieldCheck size={14} />} Approve
                  </button>}
            </div>
          ))}
        </div> : <div className="empty-state wc-empty"><Code2 size={22} /><strong>No mapping rules for this entity/provider</strong><span>Create explicit rules for source fields before previewing a useful canonical record.</span></div>}
      </div>

      {schemaResult && <div className="wc-data-result">
        <div className="wc-result-heading">
          <span><Code2 size={15} /> Sanitized source schema</span>
          <small>{schemaResult.provider} · {schemaResult.entity_type} · {schemaResult.sample_count} sample record(s)</small>
        </div>
        <div className="universal-schema-fields">
          {(schemaResult.schema?.fields || []).map((field: AnyRecord) => (
            <div key={field.path}>
              <strong>{field.path}</strong>
              <small>{(field.types || []).join(" | ")}{field.nullable ? " · nullable" : ""}</small>
            </div>
          ))}
        </div>
        <small className="muted-copy">Hash: {schemaResult.schema_hash} · Field names/types only; values are not stored.</small>
      </div>}

      {result && <div className="wc-data-result">
        <div className="wc-result-heading">
          <span><CheckCircle2 size={15} /> Canonical result · {result.mapping?.status}</span>
          <small>{result.mapping?.entity_type} · schema {result.mapping?.schema_version}</small>
        </div>
        <pre>{JSON.stringify(result.mapping?.canonical, null, 2)}</pre>
        {result.mapping?.issues?.length > 0 && <div className="universal-map-issues">
          <strong>Review issues</strong>
          {result.mapping.issues.map((issue: AnyRecord, index: number) => (
            <div key={issue.code + "-" + index}>
              <span>{issue.severity.toUpperCase()} · {issue.code}</span>
              <small>{issue.message}{issue.source_path ? " · source: " + issue.source_path : ""}</small>
            </div>
          ))}
        </div>}
        <small className="muted-copy">Rules applied: {result.rules_applied} / {result.rules_evaluated} · Writes performed: 0 · Identity policy: {result.mapping?.identity_policy}</small>
      </div>}

      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </section>
  );
}