import { useCallback, useEffect, useState } from "react";
import Sparkline from "./components/Sparkline";
import TopologyGraph from "./components/TopologyGraph";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export default function App() {
  const [tab, setTab] = useState("command");
  const [health, setHealth] = useState(null);
  const [services, setServices] = useState([]);
  const [edges, setEdges] = useState([]);
  const [faultCatalog, setFaultCatalog] = useState({});
  const [recoveryActions, setRecoveryActions] = useState({});
  const [selectedServiceId, setSelectedServiceId] = useState("orders-api");
  const [sentinel, setSentinel] = useState({
    autonomous_mode: true,
    stats: { active_incidents: 0, resolved_incidents: 0, avg_mttr_seconds: 0, estimated_savings_usd: 0 },
    incidents: [],
    audit_log: [],
    knowledge_base: [],
  });
  const [selectedAction, setSelectedAction] = useState("");
  const [reportMarkdown, setReportMarkdown] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const refreshAll = useCallback(async () => {
    try {
      const [hRes, tRes, sRes] = await Promise.all([
        fetch(`${API_BASE}/health`),
        fetch(`${API_BASE}/services/telemetry`),
        fetch(`${API_BASE}/sentinel/state`),
      ]);
      if (!hRes.ok || !tRes.ok || !sRes.ok) {
        throw new Error("Backend API returned an error");
      }
      const [hData, tData, sData] = await Promise.all([
        hRes.json(),
        tRes.json(),
        sRes.json(),
      ]);
      setHealth(hData);
      setServices(tData.services || []);
      setEdges(tData.edges || []);
      setFaultCatalog(tData.fault_catalog || {});
      setRecoveryActions(tData.recovery_actions || {});
      setSentinel(sData);
      setError("");
    } catch (err) {
      setHealth(null);
      setError(err.message || "Unable to connect to backend");
    }
  }, []);

  useEffect(() => {
    refreshAll();
    const timer = setInterval(refreshAll, 2500);
    return () => clearInterval(timer);
  }, [refreshAll]);

  const runScan = async () => {
    setBusy(true);
    try {
      const res = await fetch(`${API_BASE}/sentinel/scan`, { method: "POST" });
      const data = await res.json();
      setNotice(
        data.anomalies_detected > 0
          ? `Sentinel detected ${data.anomalies_detected} anomaly signal(s) → ${data.status}`
          : "Scan complete: all services operating within normal baseline."
      );
      await refreshAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const injectChaos = async (faultType) => {
    setBusy(true);
    try {
      await fetch(`${API_BASE}/services/chaos`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fault_type: faultType }),
      });
      const scanRes = await fetch(`${API_BASE}/sentinel/scan`, { method: "POST" });
      const scanData = await scanRes.json();
      setNotice(`Injected '${faultType}' → Sentinel status: ${scanData.status}`);
      await refreshAll();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const toggleAutonomous = async () => {
    setBusy(true);
    try {
      await fetch(`${API_BASE}/sentinel/mode`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ autonomous_mode: !sentinel.autonomous_mode }),
      });
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async (incident) => {
    setBusy(true);
    try {
      const actionToRun = selectedAction || incident.rca.recommended_action;
      const res = await fetch(`${API_BASE}/sentinel/incidents/${incident.id}/approve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: actionToRun,
          service_id: incident.rca.root_service,
          approved_by: "sre-operator",
        }),
      });
      const data = await res.json();
      setSelectedAction("");
      setNotice(
        data.incident?.verification?.verified
          ? `Recovery verified for ${incident.id} in ${data.incident.mttr_seconds}s.`
          : `Verification failed — see suggested fallback.`
      );
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async (incidentId) => {
    setBusy(true);
    try {
      await fetch(`${API_BASE}/sentinel/incidents/${incidentId}/reject`, { method: "POST" });
      setNotice(`Remediation rejected for ${incidentId}.`);
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const resetInfra = async () => {
    setBusy(true);
    try {
      await fetch(`${API_BASE}/services/reset`, { method: "POST" });
      setSelectedAction("");
      setNotice("Infrastructure reset to clean baseline.");
      await refreshAll();
    } finally {
      setBusy(false);
    }
  };

  const loadReport = async (incidentId) => {
    const res = await fetch(`${API_BASE}/sentinel/incidents/${incidentId}/report`);
    const data = await res.json();
    setReportMarkdown(data.markdown || "");
    setTab("reports");
  };

  const downloadReport = () => {
    if (!reportMarkdown) return;
    const blob = new Blob([reportMarkdown], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "sentinel-incident-report.md";
    a.click();
    URL.revokeObjectURL(url);
  };

  const latestIncident = sentinel.incidents?.[0] || null;
  const selectedSvc = services.find((s) => s.id === selectedServiceId) || services[0] || null;
  const healthyCount = services.filter((s) => s.status === "healthy").length;
  const healthScore = services.length ? Math.round((healthyCount / services.length) * 100) : 0;
  const stats = sentinel.stats || {};

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className={`brand-dot ${healthScore < 100 ? "alert" : ""}`} />
          <div className="title-group">
            <h1>Project Sentinel — Autonomous Cloud Operations</h1>
            <p className="subtitle">
              Multi-Agent Self-Healing SRE · Dockerized-VITians
            </p>
          </div>
        </div>

        <div className="controls">
          <span className={`badge ${health ? "badge-healthy" : "badge-critical"}`}>
            {health ? "API Online" : "API Offline"}
          </span>
          <span className="badge badge-info">
            {health?.ai_key_loaded ? "Gemini 2.5 Flash" : "Heuristic AI Fallback"}
          </span>
          <button type="button" className="btn" onClick={toggleAutonomous} disabled={busy}>
            Mode: {sentinel.autonomous_mode ? "Auto Low-Risk" : "Human Gate All"}
          </button>
          <button type="button" className="btn btn-primary" onClick={runScan} disabled={busy}>
            Scan & Diagnose
          </button>
          <button type="button" className="btn" onClick={resetInfra} disabled={busy}>
            Reset Cluster
          </button>
        </div>
      </header>

      {error && (
        <div className="card card-critical" style={{ marginTop: "1rem" }}>
          <strong>Connection Error:</strong> {error} (<code>{API_BASE}</code>)
        </div>
      )}
      {notice && <div className="toast">{notice}</div>}

      <section className="kpi-strip">
        <div className="kpi-card">
          <div className="kpi-label">Cluster Health</div>
          <div className="kpi-value">{healthScore}%</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Active Incidents</div>
          <div className="kpi-value">{stats.active_incidents ?? 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Resolved (Self-Healed)</div>
          <div className="kpi-value">{stats.resolved_incidents ?? 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Mean Time to Recover</div>
          <div className="kpi-value">{stats.avg_mttr_seconds ?? 0}s</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Est. SLA Savings</div>
          <div className="kpi-value">${stats.estimated_savings_usd ?? 0}</div>
        </div>
      </section>

      <nav className="tabs">
        <button type="button" className={`tab-btn ${tab === "command" ? "active" : ""}`} onClick={() => setTab("command")}>
          Command Center
        </button>
        <button type="button" className={`tab-btn ${tab === "logs" ? "active" : ""}`} onClick={() => setTab("logs")}>
          Live Telemetry & Logs
        </button>
        <button type="button" className={`tab-btn ${tab === "kb" ? "active" : ""}`} onClick={() => setTab("kb")}>
          Knowledge Base & Audit ({sentinel.audit_log.length})
        </button>
        <button type="button" className={`tab-btn ${tab === "reports" ? "active" : ""}`} onClick={() => setTab("reports")}>
          Incident Reports ({sentinel.incidents.length})
        </button>
      </nav>

      {tab === "command" && (
        <>
          <h2 className="section-title">Service Dependency Topology & Live Inspector</h2>
          <section className="two-col">
            <div className="card">
              <div className="service-head">
                <div>
                  <h3 className="service-name">Live Architecture Map</h3>
                  <div className="service-meta">Click any node to inspect real-time trendlines and logs</div>
                </div>
                <span className="badge badge-info">{services.length} Services</span>
              </div>
              <TopologyGraph
                services={services}
                edges={edges}
                selectedId={selectedSvc?.id}
                onSelect={setSelectedServiceId}
                rootServiceId={
                  latestIncident && latestIncident.status !== "resolved"
                    ? latestIncident.rca.root_service
                    : null
                }
              />
            </div>

            {selectedSvc && (
              <div className={`card ${selectedSvc.status !== "healthy" ? `card-${selectedSvc.status}` : ""}`}>
                <div className="service-head">
                  <div>
                    <h3 className="service-name">{selectedSvc.name}</h3>
                    <div className="service-meta">
                      <code>{selectedSvc.id}</code> · {selectedSvc.version} · {selectedSvc.replicas}x replicas
                    </div>
                  </div>
                  <span className={`badge badge-${selectedSvc.status}`}>{selectedSvc.status}</span>
                </div>
                <div className="metrics-grid">
                  <div className="metric-box">
                    <div className="metric-label">CPU</div>
                    <div className="metric-val">{selectedSvc.metrics.cpu_percent}%</div>
                    <Sparkline
                      values={(selectedSvc.series || []).map((p) => p.cpu_percent)}
                      color="#38bdf8"
                      maxVal={100}
                    />
                  </div>
                  <div className="metric-box">
                    <div className="metric-label">Memory</div>
                    <div className="metric-val">{selectedSvc.metrics.memory_percent}%</div>
                    <Sparkline
                      values={(selectedSvc.series || []).map((p) => p.memory_percent)}
                      color="#a78bfa"
                      maxVal={100}
                    />
                  </div>
                  <div className="metric-box">
                    <div className="metric-label">Latency</div>
                    <div className="metric-val">{selectedSvc.metrics.latency_ms} ms</div>
                    <Sparkline
                      values={(selectedSvc.series || []).map((p) => p.latency_ms)}
                      color="#fbbf24"
                      maxVal={1000}
                    />
                  </div>
                  <div className="metric-box">
                    <div className="metric-label">Error Rate</div>
                    <div className="metric-val">{selectedSvc.metrics.error_rate_percent}%</div>
                    <Sparkline
                      values={(selectedSvc.series || []).map((p) => p.error_rate_percent)}
                      color="#f87171"
                      maxVal={40}
                    />
                  </div>
                </div>
              </div>
            )}
          </section>

          <h2 className="section-title">Controlled Chaos Failure Injector (1-Click Demo)</h2>
          <section className="card">
            <div className="chaos-bar">
              {Object.entries(faultCatalog).map(([faultKey, info]) => (
                <button
                  key={faultKey}
                  type="button"
                  className="btn btn-danger"
                  disabled={busy}
                  onClick={() => injectChaos(faultKey)}
                  title={info.description}
                >
                  Inject: {info.label}
                </button>
              ))}
            </div>
          </section>

          <h2 className="section-title">Multi-Agent Investigation, Safeguards & Timeline</h2>
          <section className="two-col">
            <div className="card">
              {!latestIncident ? (
                <p className="muted">
                  Cluster is healthy. Inject any chaos scenario above to watch Observer → Investigator → Predictor → Remediator respond live.
                </p>
              ) : (
                <>
                  <div className="service-head">
                    <div>
                      <h3 className="service-name">
                        {latestIncident.id} · {latestIncident.priority} · Root: <code>{latestIncident.rca.root_service}</code>
                      </h3>
                      <div className="service-meta">
                        {latestIncident.rca.model_used} · {Math.round(latestIncident.rca.confidence * 100)}% conf · Impacted: {latestIncident.rca.affected_chain.join(" → ")}
                      </div>
                    </div>
                    <span className={`badge badge-${latestIncident.status}`}>
                      {latestIncident.status.replace("_", " ")}
                    </span>
                  </div>

                  <p style={{ marginTop: "0.75rem" }}>
                    <strong>Root Cause:</strong> {latestIncident.rca.root_cause}
                  </p>

                  <div className="agent-grid">
                    {(latestIncident.rca.agent_trace || []).map((step, i) => (
                      <div key={i} className="agent-card">
                        <div className="agent-title">{step.agent}</div>
                        <div className="agent-role">{step.role}</div>
                        <div>{step.finding}</div>
                      </div>
                    ))}
                  </div>

                  <div style={{ marginTop: "0.85rem" }}>
                    <strong style={{ fontSize: "0.84rem" }}>Operational Evidence:</strong>
                    <ul className="evidence-list">
                      {latestIncident.rca.evidence.map((ev, idx) => (
                        <li key={idx}>{ev}</li>
                      ))}
                    </ul>
                  </div>

                  <div style={{ marginTop: "0.85rem" }}>
                    <strong style={{ fontSize: "0.84rem" }}>Remediation Runbook:</strong>
                    <ul className="runbook-list">
                      {(latestIncident.rca.runbook_steps || []).map((s, idx) => (
                        <li key={idx}>{s}</li>
                      ))}
                    </ul>
                  </div>

                  {(latestIncident.status === "awaiting_approval" ||
                    latestIncident.status === "verification_failed") && (
                    <div className="approval-box">
                      <strong>
                        {latestIncident.status === "verification_failed"
                          ? "Recovery Verification Failed — Choose Fallback Strategy:"
                          : `Safeguard Gate (${latestIncident.rca.risk_level.toUpperCase()} Risk Action):`}
                      </strong>
                      <div className="approval-actions">
                        <select
                          value={
                            selectedAction ||
                            (latestIncident.status === "verification_failed"
                              ? latestIncident.verification?.fallback_action ||
                                latestIncident.rca.alternative_action
                              : latestIncident.rca.recommended_action)
                          }
                          onChange={(e) => setSelectedAction(e.target.value)}
                        >
                          {Object.entries(recoveryActions).map(([key, act]) => (
                            <option key={key} value={key}>
                              {act.label} ({act.risk_level} risk)
                            </option>
                          ))}
                        </select>
                        <button type="button" className="btn btn-success" disabled={busy} onClick={() => handleApprove(latestIncident)}>
                          Approve & Execute
                        </button>
                        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => handleReject(latestIncident.id)}>
                          Reject
                        </button>
                      </div>
                    </div>
                  )}

                  {latestIncident.verification && (
                    <div style={{ marginTop: "0.85rem" }}>
                      <span className={`badge ${latestIncident.verification.verified ? "badge-healthy" : "badge-critical"}`}>
                        {latestIncident.verification.verified ? "Recovery Verified" : "Verification Failed"}
                      </span>{" "}
                      <span className="muted">{latestIncident.verification.message}</span>
                    </div>
                  )}
                </>
              )}
            </div>

            <div className="card">
              <div className="service-head">
                <h3 className="service-name">Incident Timeline</h3>
                {latestIncident && (
                  <button type="button" className="btn" onClick={() => loadReport(latestIncident.id)}>
                    View Report
                  </button>
                )}
              </div>
              {!latestIncident ? (
                <p className="muted">Timeline populates when an incident is detected.</p>
              ) : (
                <ul className="timeline-list">
                  {latestIncident.timeline.map((step, idx) => (
                    <li key={idx}>
                      <span className="badge badge-info">{step.stage}</span>{" "}
                      <span>{step.message}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        </>
      )}

      {tab === "logs" && (
        <section className="services-grid" style={{ marginTop: "1rem" }}>
          {services.map((svc) => (
            <div key={svc.id} className="card">
              <div className="service-head">
                <h3 className="service-name">{svc.name} Logs</h3>
                <span className={`badge badge-${svc.status}`}>{svc.status}</span>
              </div>
              <div className="log-box" style={{ marginTop: "0.65rem" }}>
                {svc.logs.join("\n")}
              </div>
            </div>
          ))}
        </section>
      )}

      {tab === "kb" && (
        <section className="two-col" style={{ marginTop: "1rem" }}>
          <div className="card">
            <h3 className="service-name">Operational Knowledge Base (SQLite Persisted)</h3>
            {sentinel.knowledge_base.map((kb) => (
              <div key={kb.id} className="mini-item">
                <div>
                  <strong>{kb.root_service}</strong> → <code>{kb.action}</code> ({kb.success_count}x verified)
                </div>
                <div className="muted">{kb.pattern}</div>
              </div>
            ))}
          </div>

          <div className="card">
            <h3 className="service-name">Safeguard & Recovery Audit Log</h3>
            {sentinel.audit_log.length === 0 ? (
              <p className="muted">No operations audited yet.</p>
            ) : (
              sentinel.audit_log.map((entry) => (
                <div key={entry.id} className="mini-item">
                  <div>
                    <strong>{entry.actor}</strong> · <code>{entry.action}</code> on <code>{entry.target}</code> →{" "}
                    <span className="badge badge-info">{entry.outcome}</span>
                  </div>
                  {entry.details && <div className="muted">{entry.details}</div>}
                </div>
              ))
            )}
          </div>
        </section>
      )}

      {tab === "reports" && (
        <section className="two-col" style={{ marginTop: "1rem" }}>
          <div className="card">
            <h3 className="service-name">Incident History</h3>
            {sentinel.incidents.length === 0 ? (
              <p className="muted">No incidents recorded yet.</p>
            ) : (
              sentinel.incidents.map((inc) => (
                <div key={inc.id} className="mini-item" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div>
                    <strong>{inc.id}</strong> ({inc.rca.root_service}) ·{" "}
                    <span className={`badge badge-${inc.status}`}>{inc.status}</span>
                    <div className="muted">{inc.rca.root_cause}</div>
                  </div>
                  <button type="button" className="btn" onClick={() => loadReport(inc.id)}>
                    Open Report
                  </button>
                </div>
              ))
            )}
          </div>

          <div className="card">
            <div className="service-head">
              <h3 className="service-name">Post-Incident Recovery Report</h3>
              {reportMarkdown && (
                <button type="button" className="btn btn-primary" onClick={downloadReport}>
                  Download .md
                </button>
              )}
            </div>
            <pre className="log-box" style={{ marginTop: "0.75rem" }}>
              {reportMarkdown || "Select an incident on the left to generate its recovery report."}
            </pre>
          </div>
        </section>
      )}
    </div>
  );
}
