import { useEffect, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export default function App() {
  const [health, setHealth] = useState(null);
  const [healthError, setHealthError] = useState("");
  const [input, setInput] = useState("Check cloud service latency spike in us-central1");
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);

  const checkHealth = async () => {
    setHealthError("");
    try {
      const res = await fetch(`${API_BASE}/health`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setHealth(data);
    } catch (err) {
      setHealth(null);
      setHealthError(err.message || "Unable to reach backend");
    }
  };

  useEffect(() => {
    checkHealth();
  }, []);

  const handleAnalyze = async (e) => {
    e.preventDefault();
    if (!input.trim()) return;
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input }),
      });
      const data = await res.json();
      setResult(data);
    } catch (err) {
      setResult({ error: err.message });
    } finally {
      setLoading(false);
    }
  };

  return (
    <main className="container">
      <h1>AI + Cloud Hackathon Skeleton</h1>
      <p>
        API Base: <code>{API_BASE}</code>
      </p>

      <section className="card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 style={{ margin: 0, fontSize: "1.1rem" }}>Backend Health Check</h2>
          {health ? (
            <span className="badge badge-ok">Connected</span>
          ) : (
            <span className="badge badge-err">Disconnected</span>
          )}
        </div>
        {health ? (
          <pre>{JSON.stringify(health, null, 2)}</pre>
        ) : (
          <p style={{ color: "#f87171" }}>{healthError || "Checking..."}</p>
        )}
        <button type="button" onClick={checkHealth}>
          Re-check /health
        </button>
      </section>

      <section className="card">
        <h2 style={{ marginTop: 0, fontSize: "1.1rem" }}>Test POST /api/analyze</h2>
        <form onSubmit={handleAnalyze}>
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Enter sample prompt, log, or cloud config..."
          />
          <button type="submit" disabled={loading}>
            {loading ? "Running..." : "Send to Backend"}
          </button>
        </form>
        {result && <pre>{JSON.stringify(result, null, 2)}</pre>}
      </section>
    </main>
  );
}
