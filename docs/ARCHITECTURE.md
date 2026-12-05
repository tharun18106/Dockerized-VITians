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


---

# Sentinel AI Architecture

## Scope

Sentinel AI is a local-first, evidence-based monitor and recovery demonstrator for the services in this repository's Docker Compose test environment. It does not operate on arbitrary Docker hosts or production infrastructure. A cloud deployment is not part of the current implementation and must not be reported as complete without a separately verified deployment.

## Existing repository adaptation

The current monorepo remains the project root: `backend/` is the FastAPI application, `frontend/` is the React/Vite dashboard, `docs/` holds contracts and design notes, and `scripts/` holds local developer tools. Monitoring, incident, AI, recovery, and verification modules belong under `backend/`; Docker Compose and Prometheus configuration belong in the repository root and infrastructure directories. The untracked nested `Dockerized-VITians/` clone is not part of this design and must not be modified as a substitute project.

## Runtime components

- **Dashboard:** React/Vite client reads current metrics, service health, incidents, investigations, audit events, and recovery verification from the backend. A polling or WebSocket update channel must carry observed backend state, never fabricated telemetry.
- **API and collector:** FastAPI exposes the documented REST interface, samples local host/container/API telemetry, gathers authorized container health and logs, and publishes Prometheus metrics.
- **Persistence:** SQLAlchemy models persist metric samples, incidents, decisions, action results, verification outcomes, and audit entries in SQLite by default. Models and queries should remain portable to PostgreSQL.
- **Anomaly detection:** the live seven-metric baseline detector trains only after a configurable minimum of real baseline samples. A separate public NAB CPU Isolation Forest reports advisory findings; model-only alerts are blocked unless metadata and independent evaluation satisfy readiness gates. An offline causal-feature challenger is compared chronologically but is not connected to runtime alerting because validation has no anomaly positives and its holdout recall is poor. Scores are not root-cause claims or calibrated probabilities.
- **Investigation:** deterministic correlation of observed metric changes, health checks, dependency relationships, and bounded log excerpts creates evidence and a probable-cause hypothesis. Optional Gemini explanation consumes this evidence as structured input; validated deterministic text is the no-key fallback.
- **Recovery:** only fixed action identifiers are accepted. Restart is limited to configured Compose test service names, requires a recorded human approval, has a timeout, and is followed by observed health/metric verification. LLM output is never executable.
- **Test environment:** Docker Compose starts the sample frontend, Order API, database, and Prometheus. Failure injection is enabled only in that local environment and is bounded by resource limits and duration.

## Evidence and recovery flow

1. Collect a timestamped sample from actual host/container/API observations and persist it.
2. Evaluate trained anomaly and explicit threshold rules; record the features, score, detector state, and timestamp.
3. Open or update one active incident per affected service and failure class to avoid duplicate incidents for an ongoing condition.
4. Correlate current evidence with service health, dependencies, and relevant logs. Store the evidence and clearly qualify the probable cause and any uncalibrated confidence estimate.
5. Present a fixed recovery proposal with target, reason, and impact. Record rejection without action, or require an authenticated/identified human approval before checking the allowlist.
6. Execute only the predefined restart against an authorized local test service. Persist the action result and audit event.
7. Recheck container and HTTP health and collect new telemetry. Mark the outcome successful, unsuccessful, or inconclusive only from those observations; retain the measurements and elapsed time.

## API contract

The public interface is documented in [API_CONTRACT.md](API_CONTRACT.md). `/health` and `/api/analyze` are retained only for compatibility while the dashboard migrates to the Sentinel endpoints. The operational API includes health, current/history metrics, services, incidents, investigation, approval/rejection, verification, audit history, and five controlled simulation requests. Mutating endpoints validate input and return clear errors; simulation and recovery routes must be disabled or unavailable outside the local test profile.

## Security boundaries

- `.env`, local databases, model artifacts, logs, and credentials are excluded from Git; `.env.example` contains placeholders only.
- API keys stay on the backend. The LLM receives only the structured evidence required for an explanation.
- Docker actions use a strict configured service allowlist and fixed SDK calls, never shell strings or model-produced commands.
- Docker socket access is privileged. It is acceptable only for the isolated, explicitly local demo stack; do not mount it into a cloud/production deployment.
- Recovery requires an attributable human approval, bounded timeout/retry behavior, and an append-only audit record.
- Failure injection has explicit duration/resource limits and cannot target a host or service outside the Compose test environment.

## Implementation sequence

1. Finalize architecture and REST/data contracts.
2. Build the backend data models, real telemetry collection, anomaly warm-up/fallback, and incident lifecycle.
3. Add evidence-based investigation, optional schema-validated LLM explanation, approval-gated recovery, verification, and audit history.
4. Add the Compose services, Prometheus scrape configuration, and bounded local failure injection.
5. Replace the starter screen with a responsive operations dashboard backed by the live API.
6. Run backend tests, frontend production build, and the five failure-scenario checks where Docker is available; record actual results and remaining setup requirements.
