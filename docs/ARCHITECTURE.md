# Project Sentinel — Architecture & AI Documentation

## 1. System Architecture & Data Flow
Project Sentinel implements a closed-loop **Observe → Detect → Investigate → Remediate (with Safeguards) → Verify → Learn** architecture across 4 interconnected cloud microservices (`api-gateway` → `orders-api` → `redis-cache` & `postgres-db`):

1. **Telemetry & Chaos Layer (`backend/services/`):** Emits real-time CPU, memory, latency, error rate, and structured logs, and supports controlled failure injection (`cpu_spike`, `memory_leak`, `bad_deploy`, `db_pool_exhaustion`).
2. **Statistical Anomaly Detector (`backend/sentinel/detector.py`):** Maintains a rolling healthy baseline per service and computes Z-scores + threshold bounds to distinguish normal traffic jitter from critical incidents.
3. **Multi-Agent AI Engine (`backend/ai/agents.py`):**
   - **Investigator (RCA Agent):** Uses Gemini 2.5 Flash (with deterministic multi-signal fallback) to correlate logs, metrics, dependency edges, and past knowledge-base matches into a structured root-cause diagnosis.
   - **Remediation Planner & Risk Classifier:** Recommends primary and fallback recovery actions tagged with `risk_level` (`low`, `medium`, `high`).
4. **Safeguard & Verification Engine (`backend/sentinel/verifier.py`):**
   - **Human-in-the-Loop Gate:** Medium/high-risk or destructive operations (`rollback_deploy`, `reset_db_pool`, `flush_cache`) pause in `awaiting_approval` until an operator approves via the Command Center. Low-risk actions (`scale_replicas`, `restart_service`) can auto-execute in Autonomous Mode.
   - **Recovery Verification:** Re-samples service telemetry post-remediation to confirm all dependent services return to `healthy`, or flags `verification_failed` with an alternative action.
   - **Operational Knowledge Base (`backend/sentinel/store.py`):** Records verified resolutions to inform future investigations.

## 2. AI Output Evaluation
Run `backend/.venv/bin/python scripts/eval_ai.py` to benchmark RCA root-service localization and remediation selection across 4 canonical failure scenarios.

## 3. Cloud Deployment & Cost Considerations
- **Backend:** Containerized via `backend/Dockerfile` for Google Cloud Run / Render / Railway (scale-to-zero stateless API).
- **Frontend:** Static Vite React bundle deployable on Vercel / Netlify / Cloudflare Pages.
- **Cost Control:** Statistical Z-score filtering runs locally in-memory first; the LLM is only invoked once per correlated anomaly burst rather than per raw log line, keeping token spend minimal.

## 4. Reproducible Failure Demo Walkthrough
1. Start backend & frontend and confirm green health status on `http://localhost:5173`.
2. Click **Faulty Release Rollout (`bad_deploy`)** in the Chaos Injector panel.
3. Click **Scan & Diagnose** (or wait for auto-scan): Sentinel detects cascading 502s across `orders-api` and `api-gateway`, pinpoints `orders-api v2.5.0-rc1`, and pauses `rollback_deploy` (`high` risk) for approval.
4. Click **Approve & Execute**: Sentinel rolls back to `v2.4.1`, verifies recovery across all services, records the resolution in the Knowledge Base, and updates the Audit Log.

