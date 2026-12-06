import { useState } from "react";
import {
  Activity,
  AlertTriangle,
  Bot,
  Check,
  Cpu,
  FileText,
  Flame,
  RefreshCw,
  Server,
  Settings,
  ShieldCheck,
  Wrench,
  X,
} from "lucide-react";

export function ServicesMonitoringView({
  servicesTelemetry,
  metrics,
  onRefresh,
  onPushObservation,
  onPushPrometheus,
  busy,
}) {
  const [obsService, setObsService] = useState("order-api");
  const [obsMetric, setObsMetric] = useState("cpu_utilization_percent");
  const [obsValue, setObsValue] = useState("42.5");
  const [promText, setPromText] = useState("");

  const services = servicesTelemetry?.services || [];

  return (
    <div className="command-grid">
      <div className="panel">
        <div className="panel-head">
          <div>
            <h3>Live Services Telemetry</h3>
            <p className="muted">Source: GET /services/telemetry &amp; GET /api/metrics/current</p>
          </div>
          <button className="text-button" type="button" onClick={onRefresh} disabled={busy}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        {services.length ? (
          <div className="service-cards-grid">
            {services.map((svc) => (
              <div key={svc.id || svc.name} className="service-card">
                <div className="service-card-head">
                  <strong>{svc.name || svc.id}</strong>
                  <span className={`pill ${svc.status === "healthy" ? "ok" : "warn"}`}>
                    {svc.status || "unknown"}
                  </span>
                </div>
                <div className="service-metrics-row">
                  <span>CPU: {svc.cpu ?? "--"}%</span>
                  <span>Mem: {svc.memory ?? "--"}%</span>
                  <span>Lat: {svc.latency_ms ?? "--"}ms</span>
                  <span>Err: {svc.error_rate ?? "--"}%</span>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="empty-inline">
            No service telemetry loaded yet. Click Refresh or ensure the backend is reachable.
          </div>
        )}
        {metrics && (
          <div className="service-metrics-row" style={{ marginTop: 12 }}>
            <span>Control CPU: {metrics.cpu_percent?.toFixed?.(1) ?? "--"}%</span>
            <span>Control Mem: {metrics.memory_percent?.toFixed?.(1) ?? "--"}%</span>
            <span>API p95: {metrics.api_p95_latency_ms?.toFixed?.(1) ?? "--"}ms</span>
          </div>
        )}
      </div>

      <div className="panel">
        <h3>Ingest Telemetry Observation</h3>
        <p className="muted">POST /api/telemetry/observations (operator role required)</p>
        <div className="form-row">
          <input value={obsService} onChange={(e) => setObsService(e.target.value)} placeholder="Service ID" />
          <input value={obsMetric} onChange={(e) => setObsMetric(e.target.value)} placeholder="Metric name" />
          <input value={obsValue} onChange={(e) => setObsValue(e.target.value)} placeholder="Value" type="number" />
          <button
            className="text-button"
            type="button"
            disabled={busy}
            onClick={() =>
              onPushObservation({
                observations: [
                  {
                    service_id: obsService,
                    host_id: "frontend-console",
                    scope: "service",
                    metric_name: obsMetric,
                    metric_value: Number(obsValue),
                    unit: "percent",
                    data_source: "manual",
                  },
                ],
              })
            }
          >
            Submit Observation
          </button>
        </div>

        <h3 style={{ marginTop: 18 }}>Ingest Prometheus Exposition</h3>
        <p className="muted">POST /api/telemetry/prometheus</p>
        <div className="form-row">
          <textarea
            rows={3}
            value={promText}
            onChange={(e) => setPromText(e.target.value)}
            placeholder="# TYPE sentinel_cpu_utilization_percent gauge"
          />
          <button
            className="text-button"
            type="button"
            disabled={busy || !promText.trim()}
            onClick={() => onPushPrometheus({ exposition: promText, collection_interval_seconds: 30 })}
          >
            Submit Prometheus Scrape
          </button>
        </div>
      </div>
    </div>
  );
}

export function ChaosLabView({ servicesTelemetry, onInjectChaos, onResetServices, busy }) {
  const [faultType, setFaultType] = useState("cpu_spike");
  const [serviceId, setServiceId] = useState("orders-api");
  const catalog = servicesTelemetry?.fault_catalog || [
    "cpu_spike",
    "memory_leak",
    "latency_injection",
    "error_burst",
  ];

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h3>Chaos Engineering Lab</h3>
          <p className="muted">POST /services/chaos &amp; POST /services/reset (confirmation required)</p>
        </div>
        <button
          className="text-button"
          type="button"
          disabled={busy}
          onClick={() => {
            if (window.confirm("Reset all simulated service faults?")) onResetServices();
          }}
        >
          Reset All Services
        </button>
      </div>
      <div className="form-row">
        <select value={faultType} onChange={(e) => setFaultType(e.target.value)}>
          {catalog.map((f) => (
            <option key={f} value={f}>
              {f}
            </option>
          ))}
        </select>
        <input value={serviceId} onChange={(e) => setServiceId(e.target.value)} placeholder="Target service ID" />
        <button
          className="text-button danger"
          type="button"
          disabled={busy}
          onClick={() => {
            if (window.confirm(`Inject fault "${faultType}" into "${serviceId}"?`)) {
              onInjectChaos({ fault_type: faultType, service_id: serviceId || null });
            }
          }}
        >
          <Flame size={14} /> Inject Fault
        </button>
      </div>
    </div>
  );
}

export function RecoveryCenterView({ servicesTelemetry, onRecoverService, busy }) {
  const [serviceId, setServiceId] = useState("orders-api");
  const [action, setAction] = useState("restart_service");
  const actions = servicesTelemetry?.recovery_actions || [
    "restart_service",
    "scale_up",
    "flush_cache",
    "rollback_deploy",
  ];

  return (
    <div className="panel">
      <h3>Recovery Center</h3>
      <p className="muted">POST /services/recover (confirmation &amp; operator role required)</p>
      <div className="form-row">
        <input value={serviceId} onChange={(e) => setServiceId(e.target.value)} placeholder="Service ID" />
        <select value={action} onChange={(e) => setAction(e.target.value)}>
          {actions.map((a) => (
            <option key={a} value={a}>
              {a}
            </option>
          ))}
        </select>
        <button
          className="text-button"
          type="button"
          disabled={busy}
          onClick={() => {
            if (window.confirm(`Execute recovery "${action}" on "${serviceId}"?`)) {
              onRecoverService({ service_id: serviceId, action });
            }
          }}
        >
          <Wrench size={14} /> Execute Recovery
        </button>
      </div>
    </div>
  );
}

export function AiRcaView({ rcaResult, analyzeResult, onRunRca, onRunAnalyze, busy }) {
  const [query, setQuery] = useState("Investigate elevated latency and CPU utilization");

  return (
    <div className="command-grid">
      <div className="panel">
        <div className="panel-head">
          <div>
            <h3>AI Root Cause Analysis</h3>
            <p className="muted">POST /ai/rca</p>
          </div>
          <button className="text-button" type="button" disabled={busy} onClick={() => onRunRca({ anomalies: [] })}>
            <Bot size={14} /> Run AI RCA
          </button>
        </div>
        {rcaResult ? (
          <pre className="json-box">{JSON.stringify(rcaResult, null, 2)}</pre>
        ) : (
          <div className="empty-inline">Click Run AI RCA to analyze current anomalies and telemetry.</div>
        )}
      </div>

      <div className="panel">
        <h3>Diagnostic Query</h3>
        <p className="muted">POST /api/analyze</p>
        <div className="form-row">
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Diagnostic prompt" />
          <button
            className="text-button"
            type="button"
            disabled={busy || !query.trim()}
            onClick={() => onRunAnalyze({ input: query, context: {} })}
          >
            Analyze
          </button>
        </div>
        {analyzeResult && <pre className="json-box">{JSON.stringify(analyzeResult, null, 2)}</pre>}
      </div>
    </div>
  );
}

export function IncidentReportsView({
  sentinelState,
  reportData,
  onFetchReport,
  onToggleMode,
  onRunScan,
  onSentinelApprove,
  onSentinelReject,
  busy,
}) {
  const [incidentId, setIncidentId] = useState("");
  const incidents = sentinelState?.incidents || [];

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h3>Sentinel Control &amp; Incident Reports</h3>
          <p className="muted">POST /sentinel/mode, /sentinel/scan, /sentinel/incidents/&#123;id&#125;/approve|reject &amp; GET /report</p>
        </div>
        <div className="chip-row">
          <button
            className="text-button"
            type="button"
            disabled={busy}
            onClick={() => {
              const nextMode = !sentinelState?.autonomous_mode;
              if (window.confirm(`Switch Sentinel autonomous mode to ${nextMode ? "ON" : "OFF"}?`)) {
                onToggleMode({ autonomous_mode: nextMode });
              }
            }}
          >
            Mode: {sentinelState?.autonomous_mode ? "Autonomous" : "Manual"}
          </button>
          <button
            className="text-button"
            type="button"
            disabled={busy}
            onClick={() => {
              if (window.confirm("Run Sentinel anomaly scan now?")) onRunScan();
            }}
          >
            Run Scan
          </button>
        </div>
      </div>
      <div className="form-row">
        <input
          value={incidentId}
          onChange={(e) => setIncidentId(e.target.value)}
          placeholder="Incident ID"
        />
        <button
          className="text-button"
          type="button"
          disabled={busy || !incidentId.trim()}
          onClick={() => onFetchReport(incidentId.trim())}
        >
          <FileText size={14} /> Load Report
        </button>
        <button
          className="text-button"
          type="button"
          disabled={busy || !incidentId.trim()}
          onClick={() => {
            if (window.confirm(`Approve Sentinel incident #${incidentId.trim()}?`)) {
              onSentinelApprove(incidentId.trim());
            }
          }}
        >
          <Check size={14} /> Approve
        </button>
        <button
          className="text-button danger"
          type="button"
          disabled={busy || !incidentId.trim()}
          onClick={() => {
            if (window.confirm(`Reject Sentinel incident #${incidentId.trim()}?`)) {
              onSentinelReject(incidentId.trim());
            }
          }}
        >
          <X size={14} /> Reject
        </button>
      </div>
      {incidents.length > 0 && (
        <div className="chip-row" style={{ marginTop: 10 }}>
          {incidents.slice(0, 6).map((inc) => (
            <button
              key={inc.id}
              type="button"
              className="text-button"
              onClick={() => {
                setIncidentId(String(inc.id));
                onFetchReport(String(inc.id));
              }}
            >
              #{inc.id} · {inc.service_id || inc.title || "incident"}
            </button>
          ))}
        </div>
      )}
      {reportData && <pre className="json-box" style={{ marginTop: 12 }}>{JSON.stringify(reportData, null, 2)}</pre>}
    </div>
  );
}

export function SettingsRolesView({ user, isAuthenticated, health, authStatus }) {
  const rolesClaim = import.meta.env.VITE_AUTH0_AUDIENCE ? "https://sentinel.local/roles" : "roles";
  const userRoles = user?.[rolesClaim] || user?.roles || [];

  return (
    <div className="panel">
      <h3>Settings &amp; User Roles</h3>
      <p className="muted">Auth0 OIDC &amp; Backend RBAC Status</p>
      <div className="kv-list">
        <div><strong>Authenticated:</strong> {isAuthenticated ? "Yes" : "No"}</div>
        <div><strong>User:</strong> {user?.email || user?.name || "Not signed in"}</div>
        <div><strong>Assigned Roles:</strong> {Array.isArray(userRoles) && userRoles.length ? userRoles.join(", ") : "Checked by backend JWT"}</div>
        <div><strong>Backend Auth Status:</strong> {authStatus}</div>
        <div><strong>API Base URL:</strong> {import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"}</div>
        <div><strong>Backend Health:</strong> {health ? `${health.status} (${health.service})` : "Unavailable"}</div>
      </div>
    </div>
  );
}
