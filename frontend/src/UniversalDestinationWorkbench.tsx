import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, Code2, LoaderCircle, Plus, RefreshCw, ShieldCheck } from "lucide-react";

type AnyRecord = Record<string, any>;
type EntityField = { name: string; target_path: string; data_type: string; required: boolean; sensitive: boolean };
type EntityDefinition = { entity_type: string; label: string; schema_version: string; fields: EntityField[] };
type DestinationRule = {
  id: string;
  canonical_path: string;
  target_path: string;
  transforms: string[];
  approved: boolean;
  approval_status: string;
  version: number;
  description: string;
};
type Props = { workspaceId: string; token: string; canManage: boolean };

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
const TRANSFORMS = ["trim", "normalize_whitespace", "uppercase", "lowercase", "to_decimal", "to_integer"];
const CONTACT_SAMPLE = {
  entity_type: "contact",
  schema_version: "1.0.0",
  source: { provider: "generic_rest", record_id: "contact-001" },
  identifiers: {},
  attributes: { first_name: "Ada", last_name: "Lovelace", email: "ada@example.com", phone: "+1-555-0100" },
};
const CONTACT_TARGET_SCHEMA = {
  contract_id: "generic_rest.contact.preview.v1",
  version: "1.0.0",
  entity_type: "contact",
  fields: {
    givenName: { type: "string", required: true },
    emailAddress: { type: "email", required: true },
    mobile: { type: "string", required: false },
  },
  required_fields: ["givenName", "emailAddress"],
};

function payloadError(payload: AnyRecord, fallback: string) {
  if (typeof payload?.detail === "string") return payload.detail;
  if (Array.isArray(payload?.detail)) return payload.detail.map((item: AnyRecord) => item.msg || "Invalid request").join("; ");
  return fallback;
}

export default function UniversalDestinationWorkbench({ workspaceId, token, canManage }: Props) {
  const [catalog, setCatalog] = useState<EntityDefinition[]>([]);
  const [entityType, setEntityType] = useState("contact");
  const [provider, setProvider] = useState("generic_rest");
  const [canonicalText, setCanonicalText] = useState(JSON.stringify(CONTACT_SAMPLE, null, 2));
  const [schemaText, setSchemaText] = useState(JSON.stringify(CONTACT_TARGET_SCHEMA, null, 2));
  const [rules, setRules] = useState<DestinationRule[]>([]);
  const [canonicalPath, setCanonicalPath] = useState("attributes.email");
  const [targetPath, setTargetPath] = useState("emailAddress");
  const [transform, setTransform] = useState("trim");
  const [description, setDescription] = useState("");
  const [preview, setPreview] = useState<AnyRecord | null>(null);
  const [previewHistory, setPreviewHistory] = useState<AnyRecord[]>([]);
  const [selectedHistory, setSelectedHistory] = useState<AnyRecord | null>(null);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const selectedEntity = useMemo(
    () => catalog.find((item) => item.entity_type === entityType) || null,
    [catalog, entityType],
  );

  const request = useCallback(async <T = AnyRecord,>(path: string, init?: RequestInit): Promise<T> => {
    const headers = new Headers(init?.headers);
    headers.set("Authorization", "Bearer " + token.trim());
    const response = await fetch(API_BASE + path, { ...init, headers });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payloadError(payload, "Request failed (" + response.status + ")."));
    return payload as T;
  }, [token]);

  const loadCatalog = useCallback(async () => {
    const data = await request<{ items: EntityDefinition[] }>(
      "/api/v1/workspaces/" + workspaceId + "/universal-mapping/catalog",
    );
    setCatalog(data.items || []);
  }, [request, workspaceId]);

  const loadRules = useCallback(async () => {
    if (!workspaceId || !provider.trim() || !entityType) return;
    const data = await request<{ items: DestinationRule[] }>(
      "/api/v1/workspaces/" + workspaceId + "/universal-sync/profiles/"
        + encodeURIComponent(provider.trim().toLowerCase()) + "/" + encodeURIComponent(entityType) + "/rules",
    );
    setRules(data.items || []);
  }, [request, workspaceId, provider, entityType]);

  const loadPreviewHistory = useCallback(async () => {
    if (!workspaceId || !provider.trim() || !entityType) return;
    setHistoryBusy(true);
    try {
      const params = new URLSearchParams({
        provider: provider.trim().toLowerCase(),
        entity_type: entityType,
        limit: "10",
      });
      const data = await request<{ items: AnyRecord[] }>(
        "/api/v1/workspaces/" + workspaceId + "/universal-sync/payload-previews?" + params.toString(),
      );
      setPreviewHistory(data.items || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load universal preview history.");
    } finally {
      setHistoryBusy(false);
    }
  }, [request, workspaceId, provider, entityType]);

  const openHistoryPreview = useCallback(async (previewId: string) => {
    setBusy("history-" + previewId);
    setError("");
    try {
      const data = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/universal-sync/payload-previews/" + previewId,
      );
      setSelectedHistory(data);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to open saved preview.");
    } finally {
      setBusy("");
    }
  }, [request, workspaceId]);

  useEffect(() => {
    if (!workspaceId || !token.trim()) return;
    void loadCatalog().catch((e) => setError(e instanceof Error ? e.message : "Unable to load canonical entities."));
  }, [workspaceId, token, loadCatalog]);

  useEffect(() => {
    if (!workspaceId || !token.trim() || !provider.trim() || !entityType) return;
    setRules([]);
    void loadRules().catch((e) => setError(e instanceof Error ? e.message : "Unable to load destination rules."));
  }, [workspaceId, token, provider, entityType, loadRules]);

  useEffect(() => {
    if (!workspaceId || !token.trim() || !provider.trim() || !entityType) return;
    setSelectedHistory(null);
    void loadPreviewHistory();
  }, [workspaceId, token, provider, entityType, loadPreviewHistory]);

  useEffect(() => {
    if (selectedEntity?.fields.length && !selectedEntity.fields.some((field) => field.target_path === canonicalPath)) {
      setCanonicalPath(selectedEntity.fields[0].target_path);
    }
  }, [selectedEntity, canonicalPath]);

  const createRule = useCallback(async () => {
    if (!canManage || !provider.trim() || !canonicalPath.trim() || !targetPath.trim()) return;
    setBusy("create-rule");
    setError("");
    setMessage("");
    try {
      const created = await request<{ rule: DestinationRule }>(
        "/api/v1/workspaces/" + workspaceId + "/universal-sync/profiles/"
          + encodeURIComponent(provider.trim().toLowerCase()) + "/" + encodeURIComponent(entityType) + "/rules",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            canonical_path: canonicalPath.trim(),
            target_path: targetPath.trim(),
            transforms: transform === "none" ? [] : [transform],
            description: description.trim(),
          }),
        },
      );
      setTargetPath("");
      setDescription("");
      await loadRules();
      setMessage("Destination rule created as pending. An owner/admin must approve it before it is applied.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to create destination rule.");
    } finally {
      setBusy("");
    }
  }, [canManage, provider, canonicalPath, targetPath, transform, description, request, workspaceId, entityType, loadRules]);

  const approveRule = useCallback(async (ruleId: string) => {
    if (!canManage) return;
    setBusy("approve-" + ruleId);
    setError("");
    setMessage("");
    try {
      await request(
        "/api/v1/workspaces/" + workspaceId + "/universal-sync/profiles/"
          + encodeURIComponent(provider.trim().toLowerCase()) + "/" + encodeURIComponent(entityType)
          + "/rules/" + ruleId + "/approval",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approved: true, note: "Reviewed in the universal destination workbench." }),
        },
      );
      await loadRules();
      setMessage("Destination rule approved.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to approve destination rule.");
    } finally {
      setBusy("");
    }
  }, [canManage, request, workspaceId, provider, entityType, loadRules]);

  const runPreview = useCallback(async () => {
    if (!provider.trim()) {
      setError("Enter a normalized destination provider key.");
      return;
    }
    let canonical: AnyRecord;
    let targetSchema: AnyRecord;
    try {
      canonical = JSON.parse(canonicalText);
      targetSchema = JSON.parse(schemaText);
      if (!canonical || Array.isArray(canonical) || typeof canonical !== "object") throw new Error("Canonical JSON must be an object.");
      if (!targetSchema || Array.isArray(targetSchema) || typeof targetSchema !== "object") throw new Error("Target schema JSON must be an object.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Check both JSON documents.");
      return;
    }
    setBusy("preview");
    setError("");
    setMessage("");
    setPreview(null);
    try {
      const data = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/universal-sync/payload-previews/"
          + encodeURIComponent(provider.trim().toLowerCase()) + "/" + encodeURIComponent(entityType),
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ canonical, target_schema: targetSchema }),
        },
      );
      setPreview(data);
      await loadPreviewHistory();
      setMessage("Universal destination preview generated and saved to workspace history. No provider API call or business-record write was performed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to generate destination preview.");
    } finally {
      setBusy("");
    }
  }, [provider, canonicalText, schemaText, request, workspaceId, entityType, loadPreviewHistory]);

  return (
    <section className="panel-card universal-destination-panel">
      <div className="section-heading compact">
        <div><div className="eyebrow">PHASE 5.16 · PERSISTENT PREVIEW HISTORY</div><h2>Universal destination previews &amp; history</h2></div>
        <ShieldCheck size={19} />
      </div>
      <div className="wc-readonly-note">
        <ShieldCheck size={15} />
        <span>Map any registered canonical entity into a workspace-supplied target schema. This is a staging contract only—the target schema is not live-provider verified, and writes are disabled.</span>
      </div>

      <div className="wc-form-grid">
        <label className="semantic-field">
          <span>Destination provider key</span>
          <input value={provider} onChange={(event) => setProvider(event.target.value)} placeholder="example_crm_target" />
        </label>
        <label className="semantic-field">
          <span>Canonical entity</span>
          <select value={entityType} onChange={(event) => { setEntityType(event.target.value); setPreview(null); }}>
            {catalog.map((item) => <option key={item.entity_type} value={item.entity_type}>{item.label} · {item.entity_type}</option>)}
          </select>
        </label>
      </div>

      <div className="universal-destination-grid">
        <div className="universal-map-column">
          <div className="wc-result-heading"><span><Code2 size={15} /> Canonical record JSON</span></div>
          <label className="semantic-field">
            <span>Canonical record</span>
            <textarea rows={13} value={canonicalText} onChange={(event) => setCanonicalText(event.target.value)} spellCheck={false} />
          </label>
          <small className="muted-copy">The record must use the selected entity type and canonical schema version. You can paste the result from Universal Entity Mapping.</small>
        </div>
        <div className="universal-map-column">
          <div className="wc-result-heading"><span><Code2 size={15} /> Destination target schema JSON</span></div>
          <label className="semantic-field">
            <span>Target schema</span>
            <textarea rows={13} value={schemaText} onChange={(event) => setSchemaText(event.target.value)} spellCheck={false} />
          </label>
          <small className="muted-copy">Define contract_id, version, fields (target path → type), and required_fields. This schema is user-supplied, not discovered from a verified writable provider.</small>
        </div>
      </div>

      <div className="universal-destination-rule">
        <div className="wc-result-heading"><span><Plus size={15} /> Add canonical-to-target rule</span></div>
        <div className="wc-form-grid">
          <label className="semantic-field">
            <span>Canonical source field</span>
            <select value={canonicalPath} onChange={(event) => setCanonicalPath(event.target.value)}>
              {(selectedEntity?.fields || []).map((field) => (
                <option key={field.target_path} value={field.target_path}>{field.name} · {field.target_path} · {field.data_type}</option>
              ))}
            </select>
          </label>
          <label className="semantic-field">
            <span>Target field path</span>
            <input value={targetPath} onChange={(event) => setTargetPath(event.target.value)} placeholder="emailAddress" />
          </label>
          <label className="semantic-field">
            <span>Transformation</span>
            <select value={transform} onChange={(event) => setTransform(event.target.value)}>
              <option value="none">No transformation</option>
              {TRANSFORMS.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          </label>
          <label className="semantic-field">
            <span>Description (optional)</span>
            <input value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Document destination field meaning" />
          </label>
        </div>
        <div className="wc-control-actions">
          <button className="button button-secondary" onClick={() => void createRule()} disabled={!canManage || busy !== "" || !provider.trim() || !canonicalPath || !targetPath.trim()}>
            {busy === "create-rule" ? <LoaderCircle className="spin" size={15} /> : <Plus size={15} />} Create pending rule
          </button>
          <button className="button button-primary" onClick={() => void runPreview()} disabled={busy !== "" || !catalog.length}>
            {busy === "preview" ? <LoaderCircle className="spin" size={15} /> : <Code2 size={15} />} Generate payload preview
          </button>
          <button className="button button-secondary" onClick={() => void loadRules()} disabled={busy !== "" || !provider.trim()}>
            <RefreshCw size={14} /> Refresh rules
          </button>
        </div>
        {!canManage && <small className="muted-copy">Workspace owner/admin permission is required to add or approve destination rules.</small>}
      </div>

      <div className="event-sync-subsection">
        <div className="wc-result-heading"><span><ShieldCheck size={15} /> Destination mapping rules · {rules.length}</span></div>
        {rules.length ? <div className="wc-connection-list">
          {rules.map((rule) => (
            <div className="wc-connection-item" key={rule.id}>
              <span className="wc-provider-icon"><Code2 size={17} /></span>
              <span className="wc-connection-copy">
                <strong>{rule.canonical_path} → {rule.target_path}</strong>
                <small>{rule.transforms.length ? rule.transforms.join(" → ") : "no transformation"} · v{rule.version} · {rule.approval_status}</small>
              </span>
              {rule.approved
                ? <span className="status-label active">approved</span>
                : <button className="button button-secondary" onClick={() => void approveRule(rule.id)} disabled={!canManage || busy !== "" || rule.approval_status === "rejected"}>
                    {busy === "approve-" + rule.id ? <LoaderCircle className="spin" size={14} /> : <ShieldCheck size={14} />} Approve
                  </button>}
            </div>
          ))}
        </div> : <div className="empty-state wc-empty"><Code2 size={22} /><strong>No destination mappings defined</strong><span>Create and approve explicit canonical-to-target rules before generating a ready preview.</span></div>}
      </div>

      <div className="event-sync-subsection">
        <div className="wc-result-heading">
          <span><RefreshCw size={15} /> Saved universal preview history · {previewHistory.length}</span>
          <button className="button button-secondary" onClick={() => void loadPreviewHistory()} disabled={historyBusy}>
            {historyBusy ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />} Refresh history
          </button>
        </div>
        {previewHistory.length ? <div className="wc-connection-list">
          {previewHistory.map((item) => (
            <div className="wc-connection-item" key={item.id}>
              <span className="wc-provider-icon"><Code2 size={17} /></span>
              <span className="wc-connection-copy">
                <strong>{item.entity_type} → {item.provider} · {item.status}</strong>
                <small>{item.target_contract_id} v{item.target_contract_version} · {item.applied_rule_count}/{item.rule_count} rules · {item.created_at ? new Date(item.created_at).toLocaleString() : "date unavailable"}</small>
                <small>Preview fingerprint: {String(item.preview_hash || "").slice(0, 16)}… · execution disabled</small>
              </span>
              <button className="button button-secondary" onClick={() => void openHistoryPreview(item.id)} disabled={busy !== ""}>
                {busy === "history-" + item.id ? <LoaderCircle className="spin" size={14} /> : <Code2 size={14} />} View
              </button>
            </div>
          ))}
        </div> : <div className="empty-state wc-empty"><Code2 size={22} /><strong>No saved previews yet</strong><span>Generated universal previews are retained in this workspace and can be reopened here.</span></div>}
        {selectedHistory && <div className="wc-data-result">
          <div className="wc-result-heading">
            <span><CheckCircle2 size={15} /> Stored preview · {selectedHistory.status}</span>
            <small>{selectedHistory.id} · {selectedHistory.target_contract_id} v{selectedHistory.target_contract_version}</small>
          </div>
          <pre>{JSON.stringify(selectedHistory.preview, null, 2)}</pre>
        </div>}
      </div>

      {preview && <div className="wc-data-result">
        <div className="wc-result-heading">
          <span><CheckCircle2 size={15} /> Destination preview · {preview.preview?.status}</span>
          <small>{preview.preview?.entity_type} · {preview.preview?.target_contract_id} v{preview.preview?.target_contract_version}</small>
        </div>
        <pre>{JSON.stringify(preview.preview, null, 2)}</pre>
      </div>}
      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </section>
  );
}