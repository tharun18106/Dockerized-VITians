import { useEffect, useRef, useState } from "react";
import { useAuth0 } from "@auth0/auth0-react";
import {
  ServicesMonitoringView,
  ChaosLabView,
  RecoveryCenterView,
  AiRcaView,
  IncidentReportsView,
  SettingsRolesView,
} from "./components/CommandCenterViews";
import {
  Activity,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  Bell,
  Bot,
  Check,
  ChevronRight,
  CircleHelp,
  Clock3,
  Cpu,
  Database,
  FileClock,
  FileText,
  Flame,
  Gauge,
  LayoutDashboard,
  ListFilter,
  LoaderCircle,
  MemoryStick,
  Play,
  RefreshCw,
  Search,
  Server,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Timer,
  Wrench,
  X,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import "./index.css";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");
let oidcAccessToken = "";
const SIMULATIONS = [
  ["cpu", "CPU pressure", Cpu],
  ["memory", "Memory pressure", MemoryStick],
  ["api-failure", "API errors", AlertTriangle],
  ["latency", "High latency", Timer],
  ["database-failure", "Database loss", Database],
];

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(oidcAccessToken ? { Authorization: `Bearer ${oidcAccessToken}` } : {}),
      ...options.headers,
    },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(body.detail || `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return body;
}

function display(value, suffix = "", digits = 1) {
  if (value === null || value === undefined || value === "") return "--";
  return Number.isFinite(Number(value)) ? `${Number(value).toFixed(digits)}${suffix}` : "--";
}

function liveDetectionLabel(metrics, authStatus) {
  if (!metrics) {
    if (authStatus === "ready") return "Awaiting live sample";
    if (authStatus === "unavailable") return "Backend unavailable";
    return "Unavailable · authentication required";
  }
  if (metrics.detector_status === "insufficient_data") {
    return metrics.anomaly ? "Threshold alert · incomplete telemetry" : "Insufficient telemetry";
  }
  if (metrics.anomaly) return "Anomalous";
  return metrics.detector_status === "trained" ? "Normal" : "No threshold alert · warming up";
}

function dashboardRequestError(error) {
  if (error?.status === 401) {
    return "Dashboard data requires a valid, unexpired Auth0 session with the viewer role. Please log in using the Log in button above.";
  }
  if (error?.status === 403) {
    return "Your authenticated account does not grant the viewer role required to read dashboard data.";
  }
  if (error?.status === 503) {
    return "OIDC authentication is not configured or its signing keys are unavailable. Configure the trusted issuer, API audience, and JWKS URL; do not disable authentication.";
  }
  return error?.message || "Dashboard data could not be loaded.";
}

function emptyTelemetryMessage(authStatus, waitingMessage) {
  if (authStatus === "missing-token") return "Log in with Auth0 (viewer role) to view protected telemetry";
  if (authStatus === "forbidden") return "Access denied: the token does not have the viewer role";
  if (authStatus === "oidc-unavailable") return "OIDC is unavailable; configure the trusted identity provider";
  if (authStatus === "unavailable") return "Backend unavailable; telemetry could not be fetched";
  return waitingMessage;
}

function timeLabel(value) {
  return value ? new Date(value).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "--";
}

function MetricTile({ title, value, unit, icon: Icon, tone, delta, caption }) {
  return (
    <article className="metric-tile">
      <div className="metric-topline">
        <span>{title}</span>
        <span className={`metric-icon ${tone}`}><Icon size={16} /></span>
      </div>
      <div className="metric-value">{display(value, unit)}</div>
      <div className="metric-foot">
        <span className={`trend ${tone}`}>
          {delta === undefined ? <Activity size={13} /> : delta >= 0 ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />}
          {delta === undefined ? (value === null || value === undefined ? "Unavailable" : "Live sample") : `${Math.abs(delta).toFixed(1)}% vs previous`}
        </span>
        <span>{caption}</span>
      </div>
    </article>
  );
}

function StatusMark({ status }) {
  const normalized = status === "degraded" ? "critical" : status || "unavailable";
  return <span className={`status-mark ${normalized}`}><i />{normalized}</span>;
}

function ChartTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="chart-tooltip">
      <strong>{timeLabel(label)}</strong>
      {payload.map((point) => <span key={point.dataKey} style={{ color: point.color }}>{point.name}: {display(point.value, point.unit)}</span>)}
    </div>
  );
}

function App() {
  const [view, setView] = useState("overview");
  const [metrics, setMetrics] = useState(null);
  const [history, setHistory] = useState([]);
  const [services, setServices] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [audit, setAudit] = useState([]);
  const [logs, setLogs] = useState([]);
  const [health, setHealth] = useState(null);
  const [mlStatus, setMlStatus] = useState(null);
  const [mlInfo, setMlInfo] = useState(null);
  const [mlEvaluation, setMlEvaluation] = useState(null);
  const [shadowPredictions, setShadowPredictions] = useState([]);
  const [shadowDrift, setShadowDrift] = useState(null);
  const [adaptiveStatus, setAdaptiveStatus] = useState(null);
  const [adaptiveBaselines, setAdaptiveBaselines] = useState([]);
  const [adaptiveDriftEvents, setAdaptiveDriftEvents] = useState([]);
  const [eventEvaluation, setEventEvaluation] = useState(null);
  const [feedbackRecords, setFeedbackRecords] = useState([]);
  const [servicesTelemetry, setServicesTelemetry] = useState(null);
  const [sentinelState, setSentinelState] = useState(null);
  const [rcaResult, setRcaResult] = useState(null);
  const [analyzeResult, setAnalyzeResult] = useState(null);
  const [reportData, setReportData] = useState(null);
  const {
    isAuthenticated,
    isLoading: authLoading,
    error: authError,
    user,
    loginWithRedirect,
    logout,
    getAccessTokenSilently,
  } = useAuth0();
  const [oidcToken, setOidcToken] = useState("");
  const [feedbackEvidence, setFeedbackEvidence] = useState("");
  const [missedIncidentReference, setMissedIncidentReference] = useState("");
  const [missedIncidentTime, setMissedIncidentTime] = useState("");
  const [recoveryRecommendation, setRecoveryRecommendation] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [severityFilter, setSeverityFilter] = useState("all");
  const [serviceFilter, setServiceFilter] = useState("all");
  const [rejectionReason, setRejectionReason] = useState("");
  const [duration, setDuration] = useState(8);
  const [busy, setBusy] = useState(false);
  const [simulating, setSimulating] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [authStatus, setAuthStatus] = useState("checking");
  const refreshInProgress = useRef(false);

  useEffect(() => {
    oidcAccessToken = oidcToken.trim();
  }, [oidcToken]);

  useEffect(() => {
    if (authError) {
      setError(`Authentication error: ${authError.message}`);
    }
  }, [authError]);

  useEffect(() => {
    let active = true;
    async function syncToken() {
      if (authLoading) return;
      if (!isAuthenticated) {
        oidcAccessToken = "";
        setOidcToken("");
        return;
      }
      try {
        const token = await getAccessTokenSilently({
          authorizationParams: {
            audience: import.meta.env.VITE_AUTH0_AUDIENCE,
          },
        });
        if (!active) return;
        oidcAccessToken = token;
        setOidcToken(token);
      } catch (err) {
        if (!active) return;
        oidcAccessToken = "";
        setOidcToken("");
        setAuthStatus("missing-token");
        setError("Session expired or consent required. Please log in again.");
      }
    }
    syncToken();
    return () => {
      active = false;
    };
  }, [authLoading, isAuthenticated, getAccessTokenSilently]);

  async function refresh(includeSupplemental = true) {
    if (refreshInProgress.current) return;
    refreshInProgress.current = true;
    setBusy(true);
    try {
      const endpoints = [
        ["health", request("/api/health")],
        ["metrics", request("/api/metrics/current")],
        ["history", request("/api/metrics/history?limit=36")],
        ["services", request("/api/services")],
        ["incidents", request("/api/incidents?limit=100")],
        ["shadow", request("/api/telemetry/shadow?limit=30")],
      ];
      if (includeSupplemental) {
        endpoints.push(
          ["servicesTelemetry", request("/services/telemetry")],
          ["sentinelState", request("/sentinel/state")],
          ["audit", request("/api/audit-logs?limit=30")],
          ["logs", request("/api/logs?limit=40")],
          ["mlStatus", request("/api/ml/status")],
          ["mlInfo", request("/api/ml/model-info")],
          ["mlEvaluation", request("/api/ml/evaluation")],
          ["drift", request("/api/telemetry/drift")],
          ["adaptiveStatus", request("/api/adaptive/status")],
          ["adaptiveBaselines", request("/api/adaptive/baselines?limit=10")],
          ["adaptiveDriftEvents", request("/api/adaptive/drift-events?limit=20")],
          ["eventEvaluation", request("/api/evaluation/events")],
          ["feedback", oidcToken ? request("/api/feedback?limit=100") : Promise.resolve([])],
        );
      }
      const results = await Promise.allSettled(endpoints.map(([, result]) => result));
      const setters = {
        health: setHealth,
        metrics: setMetrics,
        history: setHistory,
        services: setServices,
        incidents: setIncidents,
        shadow: setShadowPredictions,
        audit: setAudit,
        logs: setLogs,
        mlStatus: setMlStatus,
        mlInfo: setMlInfo,
        mlEvaluation: setMlEvaluation,
        drift: setShadowDrift,
        adaptiveStatus: setAdaptiveStatus,
        adaptiveBaselines: setAdaptiveBaselines,
        adaptiveDriftEvents: setAdaptiveDriftEvents,
        eventEvaluation: setEventEvaluation,
        feedback: setFeedbackRecords,
        servicesTelemetry: setServicesTelemetry,
        sentinelState: setSentinelState,
      };
      results.forEach((result, index) => {
        const [key] = endpoints[index];
        if (result.status === "fulfilled") setters[key](result.value);
        if (key === "metrics") {
          if (result.status === "rejected") {
            setError(dashboardRequestError(result.reason));
            setAuthStatus(
              result.reason.status === 401 ? "missing-token" :
                result.reason.status === 403 ? "forbidden" :
                  result.reason.status === 503 ? "oidc-unavailable" : "unavailable",
            );
            setMetrics(null);
            setHistory([]);
            setServices([]);
            setIncidents([]);
            setAudit([]);
            setLogs([]);
            setMlStatus(null);
            setMlInfo(null);
            setMlEvaluation(null);
            setShadowPredictions([]);
            setShadowDrift(null);
            setAdaptiveStatus(null);
            setAdaptiveBaselines([]);
            setAdaptiveDriftEvents([]);
            setEventEvaluation(null);
            setFeedbackRecords([]);
            setRecoveryRecommendation(null);
            setSelectedId(null);
          } else {
            setError("");
            setAuthStatus("ready");
          }
        }
      });
    } finally {
      refreshInProgress.current = false;
      setBusy(false);
    }
  }

  useEffect(() => {
    if (authLoading) return;
    if (!isAuthenticated) {
      setAuthStatus("missing-token");
      return;
    }
    if (!oidcToken) return;

    setError("");
    refresh();
    const liveTimer = window.setInterval(() => refresh(false), 5000);
    const supplementalTimer = window.setInterval(() => refresh(true), 30000);
    return () => {
      window.clearInterval(liveTimer);
      window.clearInterval(supplementalTimer);
    };
  }, [authLoading, isAuthenticated, oidcToken]);

  const activeIncidents = incidents.filter((incident) => !["resolved", "rejected"].includes(incident.status));
  const resolvedIncidents = incidents.filter((incident) => incident.status === "resolved");
  const selectedIncident = incidents.find((incident) => incident.id === selectedId) || activeIncidents[0] || incidents[0];
  useEffect(() => {
    if (!selectedIncident?.id) {
      setRecoveryRecommendation(null);
      return;
    }
    request(`/api/incidents/${selectedIncident.id}/recovery-recommendation`)
      .then(setRecoveryRecommendation)
      .catch(() => setRecoveryRecommendation(null));
  }, [selectedIncident?.id]);
  const filteredIncidents = incidents.filter((incident) =>
    (severityFilter === "all" || incident.severity === severityFilter) &&
    (serviceFilter === "all" || incident.service === serviceFilter),
  );
  const previous = history.length > 1 ? history[history.length - 2] : null;
  const trend = (key) => {
    if (!previous || !metrics || metrics[key] === null || metrics[key] === undefined ||
        previous[key] === null || previous[key] === undefined) return undefined;
    const change = Number(metrics[key]) - Number(previous[key]);
    return Number.isFinite(change) ? change : undefined;
  };
  const optimizedEvaluation = mlEvaluation?.optimization?.metrics;
  const comparisonMetrics = [
    { metric: "Precision", baseline: mlEvaluation?.precision, challenger: optimizedEvaluation?.precision },
    { metric: "Recall", baseline: mlEvaluation?.recall, challenger: optimizedEvaluation?.recall },
    { metric: "F1", baseline: mlEvaluation?.f1_score, challenger: optimizedEvaluation?.f1_score },
    { metric: "False-positive rate", baseline: mlEvaluation?.false_positive_rate, challenger: optimizedEvaluation?.false_positive_rate },
  ].filter((item) => Number.isFinite(item.baseline) || Number.isFinite(item.challenger));

  async function runSimulation(scenario) {
    setSimulating(scenario);
    setNotice("");
    setError("");
    try {
      const result = await request(`/api/simulations/${scenario}`, {
        method: "POST",
        body: JSON.stringify({ duration_seconds: Number(duration) }),
      });
      setNotice(`${result.scenario.replaceAll("-", " ")} injection active for ${result.duration_seconds}s.`);
      await refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setSimulating("");
    }
  }

  async function collectPrometheus() {
    setError("");
    try {
      const result = await request("/api/telemetry/prometheus/collect", { method: "POST" });
      setNotice(`Prometheus collection: ${result.accepted} ingested, ${result.duplicates} duplicate samples skipped.`);
      await refresh();
    } catch (err) {
      setError(err.message);
    }
  }

  async function investigate(incident) {
    try {
      await request(`/api/incidents/${incident.id}/investigate`, { method: "POST", body: "{}" });
      setSelectedId(incident.id);
      await refresh();
    } catch (err) {
      setError(err.message);
    }
  }

  async function decide(incident, decision) {
    if (!oidcToken.trim()) return setError("Log in with an operator account before deciding.");
    const route = decision === "approve" ? "approve" : "reject";
    const payload = decision === "approve" ? {} : { reason: rejectionReason.trim() };
    if (decision === "reject" && payload.reason.length < 3) return setError("Add a short reason before rejecting recovery.");
    try {
      const result = await request(`/api/incidents/${incident.id}/${route}`, { method: "POST", body: JSON.stringify(payload) });
      setNotice(decision === "approve" ? `Recovery verification: ${result.verification?.outcome || "pending"}.` : "Recovery rejection recorded; no action was executed.");
      setError("");
      setRejectionReason("");
      await refresh();
    } catch (err) {
      setError(err.message);
    }
  }

  async function submitFeedback(prediction, classification) {
    if (!oidcToken.trim()) return setError("Log in with an operator account before submitting feedback.");
    try {
      const predictionId = prediction?.id ?? null;
      const reference = prediction ? null : missedIncidentReference.trim();
      if (!prediction && !reference) return setError("Enter an incident reference for a missed incident.");
      const payload = {
        prediction_id: predictionId,
        classification,
        incident_reference: reference || undefined,
        incident_occurred_at: !prediction && missedIncidentTime ? new Date(missedIncidentTime).toISOString() : undefined,
        supporting_evidence: { note: feedbackEvidence.trim(), source: "dashboard" },
        idempotency_key: crypto.randomUUID(),
      };
      await request("/api/feedback", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setNotice("Human feedback recorded for evaluation only; it is not used as a training label.");
      setError("");
      setFeedbackEvidence("");
      await refresh();
    } catch (err) {
      setError(err.message);
    }
  }

  async function runCommandAction(path, options = {}, successMsg = "", setter = null) {
    try {
      setError("");
      const data = await request(path, options);
      if (setter) setter(data);
      if (successMsg) setNotice(successMsg);
      await refresh(true);
    } catch (err) {
      setError(err.message || "Request failed.");
    }
  }

  const nav = [
    ["overview", "Overview", LayoutDashboard],
    ["services", "Services Monitoring", Server],
    ["chaos", "Chaos Lab", Flame],
    ["recovery", "Recovery Center", Wrench],
    ["shadow", "Anomaly Detection", ShieldAlert],
    ["incidents", "Incidents", Bell, activeIncidents.length],
    ["rca", "AI Root Cause", Bot],
    ["reports", "Incident Reports", FileText],
    ["settings", "Settings & Roles", Settings],
  ];

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-lockup">
          <div className="brand-mark"><Activity size={19} strokeWidth={2.5} /></div>
          <div><strong>Sentinel<span>AI</span></strong><small>RELIABILITY CONTROL</small></div>
        </div>
        <div className="workspace-label">WORKSPACE</div>
        <nav className="side-nav" aria-label="Main navigation">
          {nav.map(([key, label, Icon, count]) => (
            <button key={key} type="button" className={view === key ? "nav-item selected" : "nav-item"} onClick={() => setView(key)}>
              <Icon size={17} /><span>{label}</span>{count > 0 && <b>{count}</b>}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="environment"><span className="pulse-dot" />SHADOW MODE · NO ML RECOVERY</div>
          <div className="environment">{health?.local_test_mode ? "ISOLATED COMPOSE TEST" : "LOCAL DEV · RECOVERY OFF"}</div>
          <div className="sidebar-version"><span>Control plane</span><strong>v1.0.0</strong></div>
          <div className="sidebar-version"><span>Telemetry</span><strong>{metrics?.telemetry_scope || "waiting"}</strong></div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div className="breadcrumb"><span>Operations</span><ChevronRight size={14} /><strong>{nav.find(([key]) => key === view)?.[1]}</strong></div>
          <div className="topbar-tools">
            <span className="live-state"><i /> LIVE · 5s</span>
            {authLoading ? (
              <span className="eyebrow">Authenticating...</span>
            ) : isAuthenticated ? (
              <>
                <span className="eyebrow" title={user?.email || user?.name || "Authenticated"}>
                  {user?.name || user?.email || "Authenticated"}
                </span>
                <button
                  className="text-button"
                  type="button"
                  onClick={() => logout({ logoutParams: { returnTo: window.location.origin } })}
                >
                  Log out
                </button>
              </>
            ) : (
              <button className="text-button" type="button" onClick={() => loginWithRedirect()}>
                Log in
              </button>
            )}
            <button className="icon-button" type="button" title="Refresh telemetry" aria-label="Refresh telemetry" onClick={refresh} disabled={busy}>
              <RefreshCw size={16} className={busy ? "spin" : ""} />
            </button>
            <div className="avatar">ID</div>
          </div>
        </header>

        <div className="page-content">
          <div className="page-heading">
            <div>
              <div className="eyebrow">OBSERVABILITY / CONTROL PLANE</div>
              <h1>{view === "overview" ? "System overview" : view === "incidents" ? "Incident center" : "Incident history"}</h1>
              <p>{view === "overview" ? "Live service signals and approved recovery operations." : view === "incidents" ? "Investigate signals with their source evidence." : view === "shadow" ? "Advisory predictions, human review and drift; no automated recovery." : "Review decisions, outcomes, and operator activity."}</p>
            </div>
            <div className="updated-at"><Clock3 size={14} /> Updated {timeLabel(metrics?.timestamp)}</div>
          </div>

          {error && <div className="alert-bar error"><ShieldAlert size={16} /><span>{error}</span><button aria-label="Dismiss error" onClick={() => setError("")}><X size={15} /></button></div>}
          {notice && <div className="alert-bar success"><Check size={16} /><span>{notice}</span><button aria-label="Dismiss notice" onClick={() => setNotice("")}><X size={15} /></button></div>}

          {view === "overview" && (
            <>
              <section className="metric-grid" aria-label="Current metrics">
                <MetricTile title="CPU utilization" value={metrics?.cpu_percent} unit="%" icon={Cpu} tone="cyan" delta={trend("cpu_percent")} caption={metrics?.telemetry_scope || (authStatus === "ready" ? "Awaiting sample" : authStatus === "unavailable" ? "Backend unavailable" : "Authentication required")} />
                <MetricTile title="Memory utilization" value={metrics?.memory_percent} unit="%" icon={MemoryStick} tone="mint" delta={trend("memory_percent")} caption={metrics ? "Observed process / host" : authStatus === "ready" ? "Awaiting sample" : "Unavailable until authenticated"} />
                <MetricTile title="API latency" value={metrics?.api_latency_ms} unit=" ms" icon={Gauge} tone="amber" delta={trend("api_latency_ms")} caption={metrics ? "Recent Order API mean" : authStatus === "ready" ? "Waiting for request samples" : "Unavailable until authenticated"} />
                <MetricTile title="HTTP 5xx rate" value={metrics?.error_rate} unit="%" icon={AlertTriangle} tone="rose" delta={trend("error_rate")} caption={metrics ? `${display(metrics.request_rate, " req/s", 2)} request rate` : authStatus === "ready" ? "Waiting for request samples" : "Unavailable until authenticated"} />
              </section>

              <section className="chart-grid">
                <article className="surface chart-panel">
                  <div className="section-heading"><div><span className="eyebrow">RESOURCE SIGNALS</span><h2>CPU & memory</h2></div><span className="chart-legend"><i className="legend-cpu" /> CPU <i className="legend-memory" /> Memory</span></div>
                  {history.length > 1 ? <ResponsiveContainer width="100%" height={230}><AreaChart data={history} margin={{ top: 8, right: 10, left: -20, bottom: 0 }}>
                    <defs><linearGradient id="cpuFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#55d6e8" stopOpacity={0.22} /><stop offset="100%" stopColor="#55d6e8" stopOpacity={0} /></linearGradient></defs>
                    <CartesianGrid stroke="#25313b" strokeDasharray="3 5" vertical={false} /><XAxis dataKey="timestamp" tickFormatter={timeLabel} tickLine={false} axisLine={false} minTickGap={30} /><YAxis domain={[0, 100]} tickLine={false} axisLine={false} /><Tooltip content={<ChartTooltip />} />
                    <Area type="monotone" dataKey="cpu_percent" name="CPU" unit="%" stroke="#55d6e8" fill="url(#cpuFill)" strokeWidth={2} isAnimationActive={false} />
                    <Area type="monotone" dataKey="memory_percent" name="Memory" unit="%" stroke="#84d9b2" fill="transparent" strokeWidth={2} isAnimationActive={false} />
                  </AreaChart></ResponsiveContainer> : <div className="chart-empty"><Activity size={20} />{emptyTelemetryMessage(authStatus, "Collecting telemetry samples")}</div>}
                </article>
                <article className="surface chart-panel">
                  <div className="section-heading"><div><span className="eyebrow">REQUEST HEALTH</span><h2>API response time</h2></div><span className="chart-legend"><i className="legend-latency" /> Latency</span></div>
                  {history.length > 1 ? <ResponsiveContainer width="100%" height={230}><LineChart data={history} margin={{ top: 8, right: 10, left: -20, bottom: 0 }}>
                    <CartesianGrid stroke="#25313b" strokeDasharray="3 5" vertical={false} /><XAxis dataKey="timestamp" tickFormatter={timeLabel} tickLine={false} axisLine={false} minTickGap={30} /><YAxis tickLine={false} axisLine={false} /><Tooltip content={<ChartTooltip />} />
                    <Line type="monotone" dataKey="api_latency_ms" name="Latency" unit=" ms" stroke="#f2bd6d" strokeWidth={2} dot={false} isAnimationActive={false} />
                  </LineChart></ResponsiveContainer> : <div className="chart-empty"><Timer size={20} />{emptyTelemetryMessage(authStatus, "Waiting for request samples")}</div>}
                </article>
              </section>

              <section className="section-block">
                <div className="section-heading section-heading-outside"><div><span className="eyebrow">DEPENDENCY MAP</span><h2>Service health</h2></div><span className="subtle">Live probes</span></div>
                <div className="service-grid">{services.map((service) => {
                  const Icon = service.id === "frontend" ? LayoutDashboard : service.id === "database" ? Database : Server;
                  return <article className="surface service-row" key={service.id}><span className={`service-icon ${service.id}`}><Icon size={17} /></span><div className="service-copy"><strong>{service.name}</strong><small>{service.detail?.active_simulation ? `Injection: ${service.detail.active_simulation}` : service.detail?.database ? `Database ${service.detail.database}` : service.detail?.detail || service.detail?.status || "Probe status"}</small></div><StatusMark status={service.status} /></article>;
                })}</div>
              </section>

              <section className="section-block simulation-block">
                <div className="section-heading section-heading-outside"><div><span className="eyebrow">SYNTHETIC ISOLATED TESTS</span><h2>Failure injection</h2></div><div className="duration-control"><label htmlFor="duration">Duration</label><select id="duration" value={duration} onChange={(event) => setDuration(event.target.value)}><option value="3">3 sec</option><option value="5">5 sec</option><option value="8">8 sec</option><option value="10">10 sec</option></select></div></div>
                <div className="sim-hint">Synthetic scenarios are not real infrastructure measurements or model evaluation evidence.</div>
                <div className="simulation-row">{SIMULATIONS.map(([key, label, Icon]) => <button key={key} className="simulation-button" type="button" onClick={() => runSimulation(key)} disabled={!health?.local_test_mode || Boolean(simulating)} title={!health?.local_test_mode ? "Available only in the isolated local Compose profile" : `Inject ${label.toLowerCase()}`}>
                  {simulating === key ? <LoaderCircle className="spin" size={16} /> : <Icon size={16} />}<span>{label}</span><Play size={12} className="play-icon" />
                </button>)}</div>
                {!health?.local_test_mode && <div className="sim-hint"><CircleHelp size={14} />Start the local Compose profile to enable bounded simulations and container recovery.</div>}
              </section>

              <section className="bottom-grid">
                <IncidentTable incidents={activeIncidents.slice(0, 5)} selectedId={selectedIncident?.id} onSelect={(item) => { setSelectedId(item.id); setView("incidents"); }} compact />
                <div className="surface summary-panel">
                  <div className="section-heading"><div><span className="eyebrow">MODEL PERFORMANCE</span><h2>Detection status</h2></div><Sparkles size={17} className="muted-icon" /></div>
                  <div className="model-state"><span className={`model-indicator ${metrics?.detector_status === "trained" ? "trained" : "warmup"}`} /><div><strong>Live baseline: {metrics?.detector_status === "trained" ? "trained" : metrics ? "warming up" : authStatus === "ready" ? "awaiting telemetry" : authStatus === "unavailable" ? "backend unavailable" : "authentication required"}</strong><small>{metrics ? `${metrics.baseline_samples ?? 0} / ${metrics.required_baseline_samples ?? 30} observed samples` : authStatus === "ready" ? "No current sample available" : "Baseline status unavailable until authenticated"}</small></div></div>
                  <div className="model-state live-detection">
                    <span className={`model-indicator ${metrics?.anomaly ? "anomalous" : metrics?.detector_status === "trained" ? "trained" : "warmup"}`} />
                    <div><strong>Live detector: {liveDetectionLabel(metrics, authStatus)}</strong><small>Anomaly score {display(metrics?.anomaly_score, "", 4)} · {metrics?.detector_method?.replaceAll("_", " ") || emptyTelemetryMessage(authStatus, "awaiting backend result")}</small></div>
                  </div>
                  <p>Public CPU model: <b>{mlStatus?.readiness || "checking"}{mlStatus?.deployment_eligible ? " · eligible" : " · advisory"}</b></p>
                  <p>Latest signal: <b>{metrics?.ml_model_anomaly ? "model flagged (advisory)" : "no CPU-model flag"}</b></p>
                  <p>Model version: <b>{mlInfo?.model_name || "Isolation Forest"}</b> · trained {timeLabel(mlInfo?.training_date_utc)}</p>
                  <p>Latest live method: <b>{metrics?.detector_method?.replaceAll("_", " ") || emptyTelemetryMessage(authStatus, "waiting for telemetry")}</b></p>
                  <p className="evaluation-disclaimer">Historical NAB holdout results — not live accuracy.</p>
                  {comparisonMetrics.length > 0 && <div className="model-chart">
                    <ResponsiveContainer width="100%" height={170}>
                      <BarChart data={comparisonMetrics}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} />
                        <XAxis dataKey="metric" tick={{ fontSize: 10 }} />
                        <YAxis domain={[0, 1]} tick={{ fontSize: 10 }} />
                        <Tooltip formatter={(value) => Number(value).toFixed(3)} />
                        <Legend />
                        <Bar dataKey="baseline" name="Original baseline" fill="#75849a" radius={[3, 3, 0, 0]} />
                        <Bar dataKey="challenger" name="Challenger" fill="#3ba88c" radius={[3, 3, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>}
                  <div className="summary-counts"><span><b>{activeIncidents.length}</b> active alerts</span><span><b>{resolvedIncidents.length}</b> resolved</span></div>
                </div>
              </section>
            </>
          )}

          {view === "incidents" && <section className="incident-workspace">
            <div className="incident-list-column">
              <div className="list-toolbar"><div><span className="eyebrow">INVESTIGATION QUEUE</span><h2>{filteredIncidents.length} incidents</h2></div><ListFilter size={17} className="muted-icon" /></div>
              <div className="filter-row"><select aria-label="Filter severity" value={severityFilter} onChange={(event) => setSeverityFilter(event.target.value)}><option value="all">All severity</option><option value="critical">Critical</option><option value="warning">Warning</option></select><select aria-label="Filter service" value={serviceFilter} onChange={(event) => setServiceFilter(event.target.value)}><option value="all">All services</option><option value="host">Host</option><option value="order-api">Order API</option><option value="database">Database</option></select></div>
              <IncidentTable incidents={filteredIncidents} selectedId={selectedIncident?.id} onSelect={(item) => setSelectedId(item.id)} />
            </div>
            <IncidentDetail incident={selectedIncident} hasAccessToken={Boolean(oidcToken.trim())} rejectionReason={rejectionReason} setRejectionReason={setRejectionReason} onInvestigate={investigate} onDecide={decide} logs={logs} localTestMode={Boolean(health?.local_test_mode)} recoveryRecommendation={recoveryRecommendation} />
          </section>}

          {view === "shadow" && <ShadowValidationPanel
            predictions={shadowPredictions}
            drift={shadowDrift}
            adaptive={adaptiveStatus}
            adaptiveBaselines={adaptiveBaselines}
            adaptiveDriftEvents={adaptiveDriftEvents}
            evaluation={eventEvaluation}
            feedback={feedbackRecords}
            token={oidcToken}
            evidence={feedbackEvidence}
            setEvidence={setFeedbackEvidence}
            missedReference={missedIncidentReference}
            setMissedReference={setMissedIncidentReference}
            missedTime={missedIncidentTime}
            setMissedTime={setMissedIncidentTime}
            onFeedback={submitFeedback}
            onCollectPrometheus={collectPrometheus}
          />}

          {view === "services" && (
            <ServicesMonitoringView
              servicesTelemetry={servicesTelemetry}
              metrics={metrics}
              onRefresh={() => refresh(true)}
              onPushObservation={(body) =>
                runCommandAction("/api/telemetry/observations", { method: "POST", body: JSON.stringify(body) }, "Observation ingested.")
              }
              onPushPrometheus={(body) =>
                runCommandAction("/api/telemetry/prometheus", { method: "POST", body: JSON.stringify(body) }, "Prometheus scrape ingested.")
              }
              busy={busy}
            />
          )}

          {view === "chaos" && (
            <ChaosLabView
              servicesTelemetry={servicesTelemetry}
              onInjectChaos={(body) =>
                runCommandAction("/services/chaos", { method: "POST", body: JSON.stringify(body) }, "Chaos fault injected.")
              }
              onResetServices={() =>
                runCommandAction("/services/reset", { method: "POST" }, "All services reset.")
              }
              busy={busy}
            />
          )}

          {view === "recovery" && (
            <RecoveryCenterView
              servicesTelemetry={servicesTelemetry}
              onRecoverService={(body) =>
                runCommandAction("/services/recover", { method: "POST", body: JSON.stringify(body) }, "Recovery action executed.")
              }
              busy={busy}
            />
          )}

          {view === "rca" && (
            <AiRcaView
              rcaResult={rcaResult}
              analyzeResult={analyzeResult}
              onRunRca={(body) =>
                runCommandAction("/ai/rca", { method: "POST", body: JSON.stringify(body) }, "AI RCA completed.", setRcaResult)
              }
              onRunAnalyze={(body) =>
                runCommandAction("/api/analyze", { method: "POST", body: JSON.stringify(body) }, "Diagnostic analysis completed.", setAnalyzeResult)
              }
              busy={busy}
            />
          )}

          {view === "reports" && (
            <IncidentReportsView
              sentinelState={sentinelState}
              reportData={reportData}
              onFetchReport={(id) =>
                runCommandAction(`/sentinel/incidents/${encodeURIComponent(id)}/report`, { method: "GET" }, "Incident report loaded.", setReportData)
              }
              onToggleMode={(body) =>
                runCommandAction("/sentinel/mode", { method: "POST", body: JSON.stringify(body) }, "Sentinel mode updated.")
              }
              onRunScan={() =>
                runCommandAction("/sentinel/scan", { method: "POST" }, "Sentinel scan completed.")
              }
              onSentinelApprove={(id) =>
                runCommandAction(`/sentinel/incidents/${encodeURIComponent(id)}/approve`, { method: "POST", body: JSON.stringify({}) }, `Incident #${id} approved.`)
              }
              onSentinelReject={(id) =>
                runCommandAction(`/sentinel/incidents/${encodeURIComponent(id)}/reject`, { method: "POST" }, `Incident #${id} rejected.`)
              }
              busy={busy}
            />
          )}

          {view === "settings" && (
            <SettingsRolesView
              user={user}
              isAuthenticated={isAuthenticated}
              health={health}
              authStatus={authStatus}
            />
          )}

          {view === "history" && <section className="history-grid">
            <div className="surface history-panel"><div className="section-heading"><div><span className="eyebrow">INCIDENT RECORD</span><h2>Resolved & rejected</h2></div><Search size={16} className="muted-icon" /></div>
              {incidents.filter((item) => ["resolved", "rejected", "recovery_failed"].includes(item.status)).length ? incidents.filter((item) => ["resolved", "rejected", "recovery_failed"].includes(item.status)).map((item) => <div className="history-item" key={item.id}><span className={`severity-pin ${item.severity}`} /><div><strong>INC-{String(item.id).padStart(4, "0")} · {item.kind.replaceAll("_", " ")}</strong><small>{item.service} · {timeLabel(item.created_at)}</small></div><StatusMark status={item.status} /><button className="text-button" onClick={() => { setSelectedId(item.id); setView("incidents"); }}>Inspect</button></div>) : <div className="empty-state">No completed incident decisions yet.</div>}
            </div>
            <div className="surface history-panel"><div className="section-heading"><div><span className="eyebrow">IMMUTABLE EVENTS</span><h2>Audit log</h2></div><ShieldCheck size={16} className="muted-icon" /></div>
              {audit.length ? audit.map((event) => <div className="audit-item" key={event.id}><span className="audit-icon"><FileClock size={14} /></span><div><strong>{event.action.replaceAll("_", " ")}</strong><small>{event.actor} · {timeLabel(event.timestamp)}{event.incident_id ? ` · INC-${String(event.incident_id).padStart(4, "0")}` : ""}</small></div></div>) : <div className="empty-state">No audit events have been recorded.</div>}
            </div>
          </section>}

          <footer className="page-footer"><span><span className="pulse-dot" />Connected to Sentinel control API</span><span>Prometheus scrape · 10s</span><span>Last sample {timeLabel(metrics?.timestamp)}</span></footer>
        </div>
      </main>
    </div>
  );
}

function IncidentTable({ incidents: items, selectedId, onSelect, compact = false }) {
  if (!items.length) return <div className="surface empty-state">No incidents match this view.</div>;
  return <div className={`surface incident-table ${compact ? "compact" : ""}`}>
    {items.map((item) => <button type="button" key={item.id} className={`incident-row ${selectedId === item.id ? "active" : ""}`} onClick={() => onSelect(item)}>
      <span className={`severity-pin ${item.severity}`} /><div className="incident-row-copy"><strong>INC-{String(item.id).padStart(4, "0")} · {item.kind.replaceAll("_", " ")}</strong><small>{item.service} <span>·</span> {timeLabel(item.created_at)}</small></div><StatusMark status={item.status} /><ChevronRight size={14} className="row-chevron" />
    </button>)}
  </div>;
}

function IncidentDetail({ incident, hasAccessToken, rejectionReason, setRejectionReason, onInvestigate, onDecide, logs, localTestMode, recoveryRecommendation }) {
  if (!incident) return <div className="surface detail-empty"><ShieldCheck size={25} /><h2>No incident selected</h2><p>Detected conditions and evidence will appear here.</p></div>;
  const canDecide = localTestMode && hasAccessToken && incident.service === "order-api" && !incident.decision && ["active", "investigating"].includes(incident.status);
  const evidence = incident.evidence || {};
  return <article className="surface incident-detail">
    <div className="detail-top"><div><span className={`severity-label ${incident.severity}`}>{incident.severity}</span><span className="incident-id">INC-{String(incident.id).padStart(4, "0")}</span></div><StatusMark status={incident.status} /></div>
    <h2>{incident.kind.replaceAll("_", " ")}</h2><p className="detail-summary">{incident.summary}</p>
    <div className="detail-meta"><span><Server size={13} />{incident.service}</span><span><Clock3 size={13} />{timeLabel(incident.created_at)}</span></div>
    {recoveryRecommendation && <div className="recovery-disabled"><ShieldCheck size={14} />Recommendation only ({recoveryRecommendation.recommendations?.[0]?.operation || "inspect_logs"}) · risks: {recoveryRecommendation.recommendations?.[0]?.risks || "brief interruption"} · rollback: {recoveryRecommendation.rollback_or_escalation} · autonomous recovery disabled.</div>}
    <div className="detail-section"><div className="detail-section-heading"><h3>Observed evidence</h3><span>{evidence.telemetry_scope || "sample"}</span></div><div className="evidence-grid">
      {[["CPU", evidence.cpu_percent, "%"], ["Memory", evidence.memory_percent, "%"], ["Latency", evidence.api_latency_ms, " ms"], ["5xx rate", evidence.error_rate, "%"]].map(([label, value, unit]) => <div className="evidence-cell" key={label}><small>{label}</small><strong>{display(value, unit)}</strong></div>)}
    </div><div className="evidence-note">Detector: {evidence.detector?.method || "threshold"} · score {display(evidence.detector?.score, "", 3)} · {evidence.detector?.baseline_samples ?? 0} baseline samples</div></div>
    {incident.root_cause && <div className="diagnosis"><div className="diagnosis-title"><Sparkles size={15} /> Investigation · {evidence.investigation_source || "evidence-backed"} · confidence {evidence.rca?.confidence || evidence.confidence_label || "not calibrated"}</div><strong>{incident.root_cause}</strong><p>{incident.explanation}</p>{evidence.supporting_evidence?.map((item) => <p className="evidence-bullet" key={item}>{item}</p>)}
      {evidence.rca && <div style={{ marginTop: "8px", fontSize: "9px", color: "#9cb1aa" }}>
        <div><strong>Affected service:</strong> {evidence.rca.affected_service}{evidence.rca.earliest_abnormal_observation ? ` · Earliest abnormal: ${evidence.rca.earliest_abnormal_observation.metric_name} (${display(evidence.rca.earliest_abnormal_observation.value)} ${evidence.rca.earliest_abnormal_observation.unit} at ${timeLabel(evidence.rca.earliest_abnormal_observation.timestamp)})` : ""}</div>
        {evidence.rca.contributing_factors?.length > 0 && <div><strong>Contributing factors (observed):</strong> {evidence.rca.contributing_factors.join(", ")}</div>}
        {evidence.rca.possible_causes?.map((c) => <div key={c}><strong>Hypothesis:</strong> {c}</div>)}
        {evidence.rca.alternative_explanations?.map((a) => <div key={a}><strong>Alternative:</strong> {a}</div>)}
        {evidence.rca.limitations?.map((l) => <div key={l}><strong>Limitation:</strong> {l}</div>)}
      </div>}
    </div>}
    {incident.verification && <div className={`verification-result ${incident.verification.outcome}`}><div><ShieldCheck size={16} /><strong>Recovery {incident.verification.outcome}</strong></div><p>{incident.verification.detail || incident.verification.reason}</p>{incident.verification.before && <small>Before CPU {display(incident.verification.before.cpu_percent, "%")} · after {display(incident.verification.after?.cpu_percent, "%")} · {incident.verification.duration_seconds}s</small>}</div>}
    {!localTestMode && incident.service === "order-api" && !incident.decision && <div className="recovery-disabled"><ShieldCheck size={14} />Restart approval is disabled outside the isolated Compose test profile.</div>}
    <div className="detail-section logs-section"><div className="detail-section-heading"><h3>Recent application logs</h3><span>{logs.length} entries</span></div>{logs.slice(-5).reverse().map((entry, index) => <div className="log-line" key={`${entry.timestamp}-${index}`}><time>{timeLabel(entry.timestamp)}</time><code>{entry.event}{entry.status ? ` · HTTP ${entry.status}` : ""}{entry.scenario ? ` · ${entry.scenario}` : ""}</code></div>)}{!logs.length && <div className="empty-inline">No Order API log entries collected.</div>}</div>
    {localTestMode && !hasAccessToken && incident.service === "order-api" && !incident.decision && <div className="recovery-disabled"><ShieldCheck size={14} />An authenticated operator token is required to decide this recovery.</div>}
    {canDecide && <div className="approval-box"><div className="approval-heading"><ShieldAlert size={16} /><div><strong>Human approval required</strong><small>Local Order API restart; dependent requests may briefly fail.</small></div></div><div className="approval-actions"><button className="approve-button" onClick={() => onDecide(incident, "approve")}><Check size={15} />Approve restart</button><button className="reject-button" onClick={() => onDecide(incident, "reject")}><X size={15} />Reject</button></div><input className="reason-input" aria-label="Rejection reason" value={rejectionReason} maxLength={500} placeholder="Reason required to reject" onChange={(event) => setRejectionReason(event.target.value)} /></div>}
    <div className="detail-footer"><span>Recommended: <b>{incident.recommended_action || "inspect_logs"}</b></span><button className="text-button" onClick={() => onInvestigate(incident)}><Sparkles size={14} />Run investigation</button></div>
  </article>;
}

function ShadowValidationPanel({
  predictions,
  drift,
  adaptive,
  adaptiveBaselines,
  adaptiveDriftEvents,
  evaluation,
  feedback,
  token,
  evidence,
  setEvidence,
  missedReference,
  setMissedReference,
  missedTime,
  setMissedTime,
  onFeedback,
  onCollectPrometheus,
}) {
  const latestByMetric = new Map();
  predictions.forEach((prediction) => {
    const key = `${prediction.observation.service_id}/${prediction.observation.metric_name}`;
    if (!latestByMetric.has(key)) latestByMetric.set(key, prediction);
  });
  const classifications = [
    ["true_positive", "Confirm true positive"],
    ["false_positive", "Mark false positive"],
    ["uncertain", "Uncertain"],
    ["under_investigation", "Investigating"],
  ];
  return <section className="shadow-workspace">
    <div className="shadow-banner"><ShieldAlert size={18} /><div><strong>SHADOW MODE · ADVISORY ONLY</strong><span>Predictions are traceable and never trigger model-based recovery or become confirmed failures automatically.</span></div></div>
    <article className="surface shadow-card adaptive-status-card">
      <div className="section-heading"><div><span className="eyebrow">ADAPTIVE AI · SHADOW</span><h2>Learning and prediction readiness</h2></div><Activity size={17} className="muted-icon" /></div>
      {adaptive ? <>
        <div className="event-metrics">
          <strong>Current detector: {adaptive.current_detector.status} · unchanged</strong>
          <span>Adaptive baseline: {adaptive.adaptive_baseline.status.replaceAll("_", " ")} · candidate status {adaptive.adaptive_baseline.latest_status?.replaceAll("_", " ") || "none"}</span>
          <span>Active baseline: {adaptive.adaptive_baseline.active_version || "none"} · latest candidate {adaptive.adaptive_baseline.latest_version || "Unavailable"}</span>
          <span>Valid baseline observations: {adaptive.adaptive_baseline.valid_baseline_observations ?? 0} · profiles {adaptive.adaptive_baseline.candidate_profiles} (min 20/profile)</span>
          <span>Telemetry freshness: {adaptive.telemetry_quality?.fresh_series_count ?? 0} fresh / {adaptive.telemetry_quality?.stale_series_count ?? 0} stale ({adaptive.telemetry_quality?.series_count ?? 0} series)</span>
          <span>ADWIN drift: {adaptive.drift.status.replaceAll("_", " ")} · {adaptive.drift.active_process_local_streams} process-local streams</span>
          <span>Persisted drift events: {adaptive.drift.persisted_events} · latest {timeLabel(adaptive.drift.latest_event_at)}</span>
          <span>River ARF: {adaptive.adaptive_random_forest.status.replaceAll("_", " ")}</span>
          <span>Risk prediction (5/15/30 min): {adaptive.risk_prediction.status} — {adaptive.risk_prediction.reason}</span>
          <span>Candidate/current comparison: unavailable until a candidate has a separate chronological evaluation.</span>
          <span>Last validated adaptive model update: none</span>
          <small>{adaptive.note}</small>
        </div>
        <div className="event-metrics">
          <strong>Historical model evaluation · not live performance</strong>
          <span>Dataset: {adaptive.historical_model_evaluation.dataset || "unavailable"}</span>
          <span>Precision {display(adaptive.historical_model_evaluation.precision, "", 4)} · recall {display(adaptive.historical_model_evaluation.recall, "", 4)} · F1 {display(adaptive.historical_model_evaluation.f1_score, "", 4)}</span>
          <span>FPR {display(adaptive.historical_model_evaluation.false_positive_rate, "", 4)} · FNR {display(adaptive.historical_model_evaluation.false_negative_rate, "", 4)} · PR-AUC {display(adaptive.historical_model_evaluation.pr_auc, "", 4)}</span>
          <span>{adaptive.historical_model_evaluation.status?.replaceAll("_", " ")} · confusion matrix {adaptive.historical_model_evaluation.confusion_matrix ? JSON.stringify(adaptive.historical_model_evaluation.confusion_matrix) : "unavailable"}</span>
        </div>
        <div className="event-metrics">
          <strong>Prometheus collection · {adaptive.telemetry_quality?.collection?.configured ? "configured" : "not configured"}</strong>
          <span>Last attempt {timeLabel(adaptive.telemetry_quality?.collection?.last_attempt_at)} · last successful collection {timeLabel(adaptive.telemetry_quality?.collection?.last_success_at)}</span>
          <span>Attempts {adaptive.telemetry_quality?.collection?.attempts ?? 0} · failures {adaptive.telemetry_quality?.collection?.failures ?? 0} · latest result {adaptive.telemetry_quality?.collection?.last_result ? `${adaptive.telemetry_quality.collection.last_result.accepted} accepted, ${adaptive.telemetry_quality.collection.last_result.duplicates} duplicates` : "unavailable"}</span>
          <span>Series {adaptive.telemetry_quality?.series_count ?? 0} · fresh {adaptive.telemetry_quality?.fresh_series_count ?? 0} · stale {adaptive.telemetry_quality?.stale_series_count ?? 0} · missing values are not zero</span>
          <small>{adaptive.telemetry_quality?.scope_invariant || "Telemetry source/scope status unavailable."}</small>
          {(adaptive.telemetry_quality?.collection?.targets || []).map((target) => <span key={`${target.job}:${target.instance}`}>Target {target.job} · {target.instance} · {target.health} · last scrape {timeLabel(target.last_scrape_at)}{target.age_seconds === null ? "" : ` · ${display(target.age_seconds, " s", 0)} ago`}</span>)}
          {!adaptive.telemetry_quality?.collection?.targets?.length && <span>Prometheus target health unavailable{adaptive.telemetry_quality?.collection?.target_status_error ? ` · ${adaptive.telemetry_quality.collection.target_status_error}` : ""}</span>}
        </div>
        <div className="shadow-table">
          {(adaptive.telemetry_quality?.series || []).slice(0, 12).map((series) => <div className="shadow-row" key={`${series.service_id}:${series.host_id}:${series.scope}:${series.data_source}:${series.metric_name}`}>
            <div><strong>{series.metric_name.replaceAll("_", " ")} · {series.service_id}</strong><small>{series.host_id} · {series.scope} · {series.data_source} · {timeLabel(series.latest_valid_at)}</small></div>
            <b>{series.valued_samples} valid / {series.sample_count} samples</b>
            <span className={series.freshness === "fresh" ? "subtle" : "shadow-alert"}>{series.freshness} · {display(series.age_seconds, " s", 0)}</span>
          </div>)}
          {!adaptive.telemetry_quality?.series?.length && <div className="empty-inline">No persisted telemetry series are available.</div>}
        </div>
      </> : <div className="empty-inline">Adaptive status is unavailable until a valid viewer token and configured OIDC provider are available.</div>}
      <div className="shadow-table">
        {adaptiveBaselines.map((item) => <div className="shadow-row" key={item.version}>
          <div><strong>{item.version}</strong><small>{item.method} · {timeLabel(item.created_at)}</small>
            {Object.entries(item.profiles || {}).map(([profileKey, profile]) => <small key={profileKey}>{profileKey} · {profile.sample_count} samples ({profile.confidence || "unrated"}) · median {display(profile.median)} · MAD {display(profile.median_absolute_deviation)} · EWMA {display(profile.ewma)} · {profile.scope}/{profile.data_source} · {profile.freshness}</small>)}
          </div>
          <b>{item.sample_count} reviewed examples</b>
          <span className="subtle">{item.status.replaceAll("_", " ")}</span>
        </div>)}
        {adaptive && !adaptiveBaselines.length && <div className="empty-inline">No validated baseline candidate exists. Candidate profiles require at least 20 on-time human-reviewed false-positive samples per metric.</div>}
      </div>
      <div className="shadow-table">
        {adaptiveDriftEvents.map((item) => <div className="shadow-row" key={item.id}>
          <div><strong>{item.metric_name.replaceAll("_", " ")} · {item.service_id}</strong><small>{item.host_id} · {item.scope} · {item.source} · {item.detector} {item.detector_version} · baseline {item.baseline_version || "none"} · {timeLabel(item.timestamp)}</small></div>
          <b>{display(item.previous_estimate)} → {display(item.current_estimate)} {item.unit}</b>
          <span className="subtle">{item.classification?.replaceAll("_", " ") || "concept drift"} · advisory</span>
        </div>)}
        {adaptive && !adaptiveDriftEvents.length && <div className="empty-inline">No persisted ADWIN drift events. The process-local detector resets on restart; drift is not a failure classifier.</div>}
      </div>
    </article>
    <div className="shadow-grid">
      <article className="surface shadow-card">
        <div className="section-heading"><div><span className="eyebrow">LIVE TELEMETRY</span><h2>Latest per-service metrics</h2></div><Activity size={17} className="muted-icon" /></div>
        <button className="text-button" type="button" onClick={onCollectPrometheus} disabled={!token.trim()}>Collect from Prometheus</button>
        <div className="shadow-table">
          {[...latestByMetric.values()].map((item) => <div className="shadow-row" key={item.id}>
            <div><strong>{item.observation.metric_name.replaceAll("_", " ")}</strong><small>{item.observation.service_id} · {item.observation.host_id} · {timeLabel(item.observation.timestamp)}</small></div>
            <b>{display(item.observation.metric_value)} {item.observation.unit}</b>
            <span className="subtle">{item.observation.observation_status}</span>
          </div>)}
          {!latestByMetric.size && <div className="empty-inline">No normalized telemetry ingested yet. Configure a protected collector or POST observations.</div>}
        </div>
      </article>
      <article className="surface shadow-card">
        <div className="section-heading"><div><span className="eyebrow">DRIFT WATCH</span><h2>Feature distribution</h2></div><Activity size={17} className="muted-icon" /></div>
        <div className="shadow-table">
          {(drift?.results || []).map((item) => <div className="shadow-row" key={`${item.service_id}:${item.metric_name}`}>
            <div><strong>{item.metric_name.replaceAll("_", " ")}</strong><small>{item.service_id} · {item.current_observations} recent samples</small></div>
            <b>PSI {display(item.psi, "", 3)}</b>
            <span className={item.drift_alert ? "shadow-alert" : "subtle"}>{item.status.replaceAll("_", " ")}</span>
          </div>)}
          {!drift?.results?.length && <div className="empty-inline">Drift needs historical and recent telemetry; insufficient data is reported explicitly.</div>}
        </div>
        <small className="evaluation-disclaimer">No automatic retraining or artifact replacement.</small>
      </article>
    </div>
    <div className="shadow-grid">
      <article className="surface shadow-card">
        <div className="section-heading"><div><span className="eyebrow">PERSISTED PREDICTIONS</span><h2>Shadow detector decisions</h2></div><span className="subtle">{predictions.length} recent</span></div>
        <div className="shadow-table">
          {predictions.map((item) => <div className="prediction-card" key={item.id}>
            <div className="prediction-heading"><div><strong>{item.observation.metric_name.replaceAll("_", " ")} · {item.observation.service_id}</strong><small>{item.detector_name} · model {item.model_version} · {timeLabel(item.observation.timestamp)}</small></div>
              <span className={item.detector_decision === "advisory_anomaly" ? "shadow-alert" : "subtle"}>{item.detector_decision.replaceAll("_", " ")}</span>
            </div>
            <p>{item.explanation} · score {display(item.anomaly_score, "", 4)} · source {item.observation.data_source}</p>
            <div className="feedback-actions">{classifications.map(([classification, label]) => <button key={classification} type="button" onClick={() => onFeedback(item, classification)} disabled={!token.trim()}>{label}</button>)}</div>
          </div>)}
          {!predictions.length && <div className="empty-inline">No shadow decisions recorded.</div>}
        </div>
      </article>
      <article className="surface shadow-card">
        <div className="section-heading"><div><span className="eyebrow">HUMAN REVIEW</span><h2>Feedback & event evaluation</h2></div><ShieldCheck size={17} className="muted-icon" /></div>
        <p className="evaluation-disclaimer">Use the OIDC access token field in the top bar. The token stays in memory and is never persisted by the dashboard.</p>
        <label className="field-label" htmlFor="feedback-evidence">Supporting evidence / review note</label>
        <textarea id="feedback-evidence" value={evidence} maxLength={1000} onChange={(event) => setEvidence(event.target.value)} placeholder="Ticket, runbook evidence, or reason for uncertainty" />
        <label className="field-label" htmlFor="missed-incident-reference">Record missed incident</label>
        <div className="missed-incident-form">
          <input id="missed-incident-reference" value={missedReference} maxLength={160} onChange={(event) => setMissedReference(event.target.value)} placeholder="Incident/ticket reference" />
          <input aria-label="Incident occurrence time" type="datetime-local" value={missedTime} onChange={(event) => setMissedTime(event.target.value)} />
          <button type="button" disabled={!token.trim() || !missedReference.trim()} onClick={() => onFeedback(null, "missed_incident")}>Record missed incident</button>
        </div>
        <div className="event-metrics">
          <strong>Reviewed events only</strong>
          <span>Incident precision {display(evaluation?.incident_precision, "", 3)}</span>
          <span>Incident recall {display(evaluation?.incident_recall, "", 3)}</span>
          <span>Missed incidents {evaluation?.missed_incidents ?? 0}</span>
          <span>Mean detection delay {display(evaluation?.mean_detection_delay_seconds, " s", 0)}</span>
          <span>Duplicate alerts suppressed {evaluation?.duplicate_alerts_suppressed ?? 0}</span>
          <span>Observation PR-AUC {display(evaluation?.observation_level?.pr_auc, "", 3)}</span>
          {Object.entries(evaluation?.false_alerts_per_service_day || {}).map(([service, rate]) => <span key={service}>False alerts · {service}: {display(rate, "/day", 2)}</span>)}
          {!Object.keys(evaluation?.false_alerts_per_service_day || {}).length && <span>False alerts per service/day unavailable until reviewed false positives and telemetry exposure exist.</span>}
          <small>{evaluation?.observation_level?.reason || "Unreviewed observations are not negative labels."}</small>
        </div>
        <div className="shadow-table feedback-history">
          <strong>Audited feedback ({feedback.length})</strong>
          {feedback.slice(0, 8).map((item) => <div className="shadow-row" key={item.id}><span>{item.classification.replaceAll("_", " ")}</span><small>{item.reviewer_id} · {timeLabel(item.reviewed_at)}</small><span className="subtle">training-ineligible</span></div>)}
        </div>
        <small className="evaluation-disclaimer">Reviewer identity comes from the validated OIDC subject; feedback is excluded from training.</small>
      </article>
    </div>
    <article className="surface shadow-card historical-card">
      <div className="section-heading"><div><span className="eyebrow">HISTORICAL BENCHMARK · NOT LIVE ACCURACY</span><h2>Model deployment status</h2></div><span className="shadow-alert">ADVISORY</span></div>
      <p>Historical NAB results and walk-forward estimates are separate from live telemetry and human-reviewed events. No untouched future benchmark exists; no model has demonstrated deployment readiness.</p>
      <p>Deployment blockers: representative independent labeled data, authenticated reviewer identity, validated per-service metric mappings, a frozen operating threshold, and shadow-mode operations review.</p>
    </article>
  </section>;
}

export default App;
