import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertCircle, ArrowRight, CheckCircle2, LoaderCircle, Play, RefreshCw, Route, ShieldCheck } from "lucide-react";

type AnyRecord = Record<string, any>;
type RouteConnection = {
  id: string;
  provider: string;
  display_name: string | null;
  external_account_id: string;
  status: string;
};
type SyncRoute = {
  id: string;
  source_connection_id: string;
  target_connection_id: string;
  entity_type: string;
  enabled: boolean;
  mode: string;
};
type WorkspaceEvent = {
  id: string;
  event_key: string;
  provider: string | null;
  connection_id: string | null;
  entity_type: string | null;
  external_record_id: string | null;
  event_type: string;
  status: string;
  attempts: number;
  last_error: string | null;
  trace_id: string | null;
  received_at: string;
};
type SyncTrigger = {
  id: string;
  event_id: string;
  event_key: string;
  event_type: string;
  entity_type: string;
  route_id: string;
  target_connection_id: string;
  status: string;
  sync_run_id: string | null;
  attempts: number;
  last_error: string | null;
};

type Props = {
  workspaceId: string;
  token: string;
  connections: RouteConnection[];
  canManage: boolean;
};

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";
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
const entityLabel = (value: string) => value.replaceAll("_", " ");

function safeError(payload: AnyRecord, fallback: string) {
  return typeof payload?.detail === "string" ? payload.detail : fallback;
}

function connectionName(connection: RouteConnection | undefined) {
  if (!connection) return "Unknown connection";
  return connection.display_name || connection.external_account_id || connection.provider;
}

export default function EventSyncRoutes({ workspaceId, token, connections, canManage }: Props) {
  const [routes, setRoutes] = useState<SyncRoute[]>([]);
  const [events, setEvents] = useState<WorkspaceEvent[]>([]);
  const [triggers, setTriggers] = useState<Record<string, SyncTrigger[]>>({});
  const [sourceId, setSourceId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [entityType, setEntityType] = useState("product");
  const [busy, setBusy] = useState("");
  const [loadingTriggers, setLoadingTriggers] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const eligibleConnections = useMemo(
    () => connections.filter((item) => item.status === "connected" && providerEntities[item.provider]),
    [connections],
  );
  const selectedSource = eligibleConnections.find((item) => item.id === sourceId);
  const selectedTarget = eligibleConnections.find((item) => item.id === targetId);
  const commonEntities = useMemo(() => {
    if (!selectedSource || !selectedTarget) return [];
    const sourceEntities = new Set(providerEntities[selectedSource.provider] || []);
    return (providerEntities[selectedTarget.provider] || []).filter((entity) => sourceEntities.has(entity));
  }, [selectedSource, selectedTarget]);
  useEffect(() => {
    if (!commonEntities.includes(entityType)) setEntityType(commonEntities[0] || "");
  }, [commonEntities, entityType]);
  const targetOptions = useMemo(
    () => eligibleConnections.filter((item) => item.id !== sourceId),
    [eligibleConnections, sourceId],
  );
  const sourceOptions = useMemo(
    () => eligibleConnections.filter((item) => item.id !== targetId),
    [eligibleConnections, targetId],
  );

  const request = useCallback(async <T = AnyRecord,>(path: string, init?: RequestInit): Promise<T> => {
    const headers = new Headers(init?.headers);
    if (token.trim()) headers.set("Authorization", "Bearer " + token.trim());
    const response = await fetch(API_BASE + path, { ...init, headers });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(safeError(payload, "Request failed (" + response.status + ")."));
    return payload as T;
  }, [token]);

  const loadRoutes = useCallback(async () => {
    const result = await request<{ items: SyncRoute[] }>(
      "/api/v1/workspaces/" + workspaceId + "/event-sync-routes",
    );
    setRoutes(result.items || []);
  }, [request, workspaceId]);

  const loadEvents = useCallback(async () => {
    const result = await request<{ items: WorkspaceEvent[] }>(
      "/api/v1/workspaces/" + workspaceId + "/events?limit=50",
    );
    setEvents(result.items || []);
  }, [request, workspaceId]);

  const refresh = useCallback(async () => {
    if (!workspaceId || !token.trim()) return;
    setBusy("refresh");
    setError("");
    try {
      await Promise.all([loadRoutes(), loadEvents()]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load event sync data.");
    } finally {
      setBusy("");
    }
  }, [workspaceId, token, loadRoutes, loadEvents]);

  useEffect(() => {
    setRoutes([]);
    setEvents([]);
    setTriggers({});
    setSourceId("");
    setTargetId("");
    setMessage("");
    setError("");
    if (workspaceId && token.trim()) void refresh();
  }, [workspaceId, token, refresh]);

  const createRoute = useCallback(async () => {
    if (!sourceId || !targetId || sourceId === targetId) {
      setError("Choose different verified source and target connections.");
      return;
    }
    if (!commonEntities.includes(entityType)) {
      setError("Choose an entity supported by both selected providers.");
      return;
    }
    setBusy("route");
    setError("");
    setMessage("");
    try {
      const result = await request<{ route: SyncRoute; created: boolean }>(
        "/api/v1/workspaces/" + workspaceId + "/event-sync-routes",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_connection_id: sourceId,
            target_connection_id: targetId,
            entity_type: entityType,
            enabled: true,
          }),
        },
      );
      await loadRoutes();
      setMessage(result.created ? "Preview route created." : "That preview route already exists.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to create event sync route.");
    } finally {
      setBusy("");
    }
  }, [sourceId, targetId, entityType, commonEntities, request, workspaceId, loadRoutes]);

  const toggleRoute = useCallback(async (route: SyncRoute) => {
    setBusy("route-" + route.id);
    setError("");
    setMessage("");
    try {
      await request(
        "/api/v1/workspaces/" + workspaceId + "/event-sync-routes/" + route.id,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !route.enabled }),
        },
      );
      await loadRoutes();
      setMessage(route.enabled ? "Preview route disabled." : "Preview route enabled.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to update preview route.");
    } finally {
      setBusy("");
    }
  }, [request, workspaceId, loadRoutes]);

  const loadTriggers = useCallback(async (eventId: string) => {
    setLoadingTriggers(eventId);
    setError("");
    try {
      const result = await request<{ items: SyncTrigger[] }>(
        "/api/v1/workspaces/" + workspaceId + "/events/" + eventId + "/sync-triggers",
      );
      setTriggers((previous) => ({ ...previous, [eventId]: result.items || [] }));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to load event sync triggers.");
    } finally {
      setLoadingTriggers("");
    }
  }, [request, workspaceId]);

  const createPreview = useCallback(async (eventId: string, triggerId: string) => {
    setBusy("trigger-" + triggerId);
    setError("");
    setMessage("");
    try {
      const result = await request<AnyRecord>(
        "/api/v1/workspaces/" + workspaceId + "/events/" + eventId
          + "/sync-triggers/" + triggerId + "/plan",
        { method: "POST" },
      );
      await loadTriggers(eventId);
      const status = result.run?.status || result.run?.run?.status || "created";
      setMessage("Read-only sync preview " + status + ". No destination records were changed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Unable to create read-only sync preview.");
      await loadTriggers(eventId);
    } finally {
      setBusy("");
    }
  }, [request, workspaceId, loadTriggers]);

  const nameFor = (id: string) => connectionName(connections.find((item) => item.id === id));

  return (
    <section className="panel-card event-sync-panel">
      <div className="section-heading compact">
        <div><div className="eyebrow">EVENT-DRIVEN PREVIEW ORCHESTRATION</div><h2>Event sync routes</h2></div>
        <Route size={19} />
      </div>
      <div className="wc-readonly-note">
        <ShieldCheck size={15} />
        <span>Routes turn normalized workspace events into durable, idempotent preview triggers. The worker creates planning intents only; a trigger reuses the bounded read-only planner for the route's canonical entity. No provider writes or automatic synchronization are enabled.</span>
      </div>

      <div className="wc-form-grid event-sync-route-form">
        <label className="semantic-field">
          <span>Source connection</span>
          <select value={sourceId} onChange={(event) => setSourceId(event.target.value)}>
            <option value="">Select source</option>
            {sourceOptions.map((item) => <option key={item.id} value={item.id}>{connectionName(item)} · {item.provider}</option>)}
          </select>
        </label>
        <label className="semantic-field">
          <span>Target connection</span>
          <select value={targetId} onChange={(event) => setTargetId(event.target.value)}>
            <option value="">Select target</option>
            {targetOptions.map((item) => <option key={item.id} value={item.id}>{connectionName(item)} · {item.provider}</option>)}
          </select>
        </label>
        <label className="semantic-field">
          <span>Canonical entity</span>
          <select value={entityType} onChange={(event) => setEntityType(event.target.value)} disabled={!commonEntities.length}>
            {commonEntities.length
              ? commonEntities.map((entity) => <option key={entity} value={entity}>{entityLabel(entity)}</option>)
              : <option value="">No shared read capability</option>}
          </select>
        </label>
      </div>
      <div className="wc-form-footer">
        <p className="muted-copy">Shared entity: {commonEntities.length ? commonEntities.map(entityLabel).join(", ") : "select two providers"} · preview only.</p>
        <button className="button button-primary" onClick={() => void createRoute()} disabled={!canManage || busy !== "" || !sourceId || !targetId || sourceId === targetId || !commonEntities.includes(entityType)}>
          {busy === "route" ? <LoaderCircle className="spin" size={15} /> : <Route size={15} />} Create preview route
        </button>
      </div>
      {!canManage && <div className="wc-note"><ShieldCheck size={15} /> Workspace owner or admin permission is required to create or enable routes.</div>}
      {eligibleConnections.length < 2 && <div className="wc-note"><AlertCircle size={15} /> At least two verified connections from providers with supported read capabilities are required before a route can be configured.</div>}
      {sourceId && targetId && !commonEntities.length && <div className="wc-note"><AlertCircle size={15} /> These providers do not currently share a supported canonical entity for event planning.</div>}

      <div className="event-sync-subsection">
        <div className="wc-result-heading">
          <span><Route size={15} /> Configured routes</span>
          <button className="button button-secondary" onClick={() => void refresh()} disabled={busy !== ""}>
            {busy === "refresh" ? <LoaderCircle className="spin" size={14} /> : <RefreshCw size={14} />} Refresh
          </button>
        </div>
        {routes.length ? <div className="wc-connection-list">
          {routes.map((route) => (
            <div className="wc-connection-item" key={route.id}>
              <span className="wc-provider-icon"><ArrowRight size={18} /></span>
              <span className="wc-connection-copy">
                <strong>{nameFor(route.source_connection_id)} → {nameFor(route.target_connection_id)}</strong>
                <small>{route.entity_type} · {route.mode} · {route.enabled ? "enabled" : "disabled"}</small>
              </span>
              <button className="button button-secondary" onClick={() => void toggleRoute(route)} disabled={!canManage || busy !== ""}>
                {busy === "route-" + route.id ? <LoaderCircle className="spin" size={14} /> : route.enabled ? "Disable" : "Enable"}
              </button>
            </div>
          ))}
        </div> : <div className="empty-state wc-empty"><Route size={23} /><strong>No preview routes configured</strong><span>Create a route between two verified product connections.</span></div>}
      </div>

      <div className="event-sync-subsection">
        <div className="wc-result-heading">
          <span><CheckCircle2 size={15} /> Recent workspace events</span>
          <button className="button button-secondary" onClick={() => void loadEvents()} disabled={busy !== ""}>
            <RefreshCw size={14} /> Refresh events
          </button>
        </div>
        {events.length ? <div className="event-sync-events">
          {events.map((event) => {
            const eventTriggers = triggers[event.id];
            return (
              <div className="event-sync-event" key={event.id}>
                <div className="event-sync-event-main">
                  <div>
                    <strong>{event.event_type}</strong>
                    <small>{event.provider || "provider"} · {event.entity_type || "entity"} · {event.external_record_id || "record ID unavailable"}</small>
                    <small>Status: {event.status} · Attempts: {event.attempts}</small>
                  </div>
                  <button className="button button-secondary" onClick={() => void loadTriggers(event.id)} disabled={loadingTriggers === event.id}>
                    {loadingTriggers === event.id ? <LoaderCircle className="spin" size={14} /> : "View triggers"}
                  </button>
                </div>
                {eventTriggers && <div className="event-sync-trigger-list">
                  {eventTriggers.length ? eventTriggers.map((trigger) => (
                    <div className="event-sync-trigger" key={trigger.id}>
                      <div>
                        <strong>{nameFor(trigger.target_connection_id)}</strong>
                        <small>{trigger.status} · Attempts: {trigger.attempts}{trigger.sync_run_id ? " · Run: " + trigger.sync_run_id.slice(0, 8) : ""}</small>
                        {trigger.last_error && <small className="event-sync-error">{trigger.last_error}</small>}
                      </div>
                      <button className="button button-primary" onClick={() => void createPreview(event.id, trigger.id)}
                        disabled={busy !== "" || !["queued_for_preview", "failed", "blocked"].includes(trigger.status)}>
                        {busy === "trigger-" + trigger.id ? <LoaderCircle className="spin" size={14} /> : <Play size={14} />}
                        {trigger.sync_run_id ? "Preview created" : "Create read-only preview"}
                      </button>
                    </div>
                  )) : <p className="muted-copy">No matching enabled preview route has created a trigger for this event.</p>}
                </div>}
              </div>
            );
          })}
        </div> : <div className="empty-state wc-empty"><CheckCircle2 size={23} /><strong>No workspace events found</strong><span>Normalized events will appear here after ingestion.</span></div>}
      </div>

      {error && <div className="alert alert-error"><AlertCircle size={16} />{error}</div>}
      {message && !error && <div className="alert semantic-message"><CheckCircle2 size={16} />{message}</div>}
    </section>
  );
}