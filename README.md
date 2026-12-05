# Project Sentinel — Autonomous Cloud Operations (Dockerized-VITians)

TRIVORA 2026 prototype demonstrating **Observe → Detect → Investigate (Multi-Agent AI RCA) → Safeguard & Remediate → Verify → Learn**.

## Quick Start (Local)

1. **Configure `.env`** at the repo root:
   ```bash
   cp .env.example .env
   # Add GEMINI_API_KEY (optional — safe heuristic fallback works offline too)
   ```

2. **Start Backend** (`/backend`):
   ```bash
   cd backend
   source .venv/bin/activate
   pip install -r requirements.txt
   uvicorn main:app --reload --port 8000
   ```

3. **Start Frontend** (`/frontend`):
   ```bash
   cd frontend
   npm install
   npm run dev
   ```
   Open `http://localhost:5173`.

## Run with Docker Compose
```bash
docker compose up --build
```

## AI Output Evaluation
```bash
backend/.venv/bin/python scripts/eval_ai.py
```

## Documentation
- [API Contract](docs/API_CONTRACT.md)
- [Architecture & Cloud Deployment](docs/ARCHITECTURE.md)

---

# Sentinel AI

**Sentinel AI** is a local-first, advisory observability demo for a Dockerized Order API. It is designed to collect container-scoped and request telemetry, detect threshold/model anomalies, correlate evidence, and require named human approval before its one allowlisted test-container restart. Live collection and recovery still require Docker-backed verification.

## Start the Demo

Prerequisites: Docker Desktop with Compose v2. If Docker Desktop is not installed on Windows, follow the installation and verification steps in [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md) before attempting deployment. Node/Python are needed only for development outside the containers.

```powershell
Copy-Item .env.example .env
```

Set `POSTGRES_PASSWORD` in `.env` to a strong local-only value. Configure `SENTINEL_OIDC_ISSUER`, `SENTINEL_OIDC_AUDIENCE`, and `SENTINEL_OIDC_JWKS_URL` for an OIDC provider before using protected dashboard/API features; unset OIDC settings make protected routes fail closed. Use access tokens with the configured roles claim (`viewer`, `operator`, or `administrator`). `GEMINI_API_KEY` is optional; without it, incident investigation uses a deterministic evidence-based explanation. Do not commit `.env` or paste tokens into source files.

```powershell
docker compose up --build
```

- Dashboard: <http://localhost:5173>
- Sentinel API and OpenAPI docs: <http://localhost:8000/docs>
- Prometheus: <http://localhost:9090>

Stop with `docker compose down`. To remove the local database and Prometheus data as well, use `docker compose down -v`; this deletes local demo history.

## What Runs

- React/Vite dashboard polls live telemetry and incidents; Recharts graphs timestamped observations.
- FastAPI control plane stores metric samples, incidents, decisions, and audit events in PostgreSQL under Compose, or SQLite for direct local development.
- Separate Order API exposes its own observed request/error/latency metrics and structured in-memory log buffer.
- Prometheus scrapes `/metrics` every 10 seconds.
- A separate shadow-validation path accepts normalized CPU, memory, disk, disk I/O, network, API latency/error/rate and availability observations. Each metric is validated/scored independently, linked to a persisted shadow prediction, and shown separately from historical model reports. Protected routes use verified OIDC roles; see [docs/SECURITY_ARCHITECTURE.md](docs/SECURITY_ARCHITECTURE.md) and [docs/SHADOW_MODE.md](docs/SHADOW_MODE.md).
- Human feedback, event-level evaluation and per-service/metric drift summaries are advisory only. Feedback is not automatically used as training data, and drift never triggers retraining or artifact replacement.
- Telemetry sources include the system-exporter container, Order API metrics and explicitly mapped Sentinel Prometheus exposition. System-exporter readings are scoped to its container, not the physical host. Prometheus query polling is fixed-query and configurable. SMD and AIOps 2018 were investigated but not downloaded or integrated; see [docs/TELEMETRY_ARCHITECTURE.md](docs/TELEMETRY_ARCHITECTURE.md) for dataset caveats.
- The live seven-feature detector begins training after the configured count of persisted normal observations. Before then, API responses explicitly report warm-up and threshold fallback. Incomplete observations report insufficient data and are not added to the baseline. Previously persisted complete normal samples seed it after process restart.
- A separately trained, one-feature Isolation Forest model uses the public NAB AWS CPU stream. Its exact features and held-out results are documented; its current false-positive rate is high, so it is advisory and not production-ready.
- Adaptive AI remains shadow-only: River ADWIN records distribution-drift events, and an operator can create an inactive median/MAD candidate from sufficiently numerous human-reviewed false positives. No adaptive model is trained/promoted and failure-risk forecasts remain unavailable; see [docs/ADAPTIVE_AI_ARCHITECTURE.md](docs/ADAPTIVE_AI_ARCHITECTURE.md).
- Optional Gemini explanation receives the incident's structured evidence and is validated with Pydantic. It cannot run commands or perform recovery.
- Failure injection is time-bounded to 10 seconds; memory injection is capped at 96 MiB and the Order API container has Compose CPU/memory limits.
- Restart is restricted to the configured `sentinel-order-api` container with the `order-api` Compose label. Rejection is audited without action; approval is audited before restart and health/telemetry are checked afterward.

## Security Boundaries

This is a local hackathon demo, not an internet-facing deployment. Published ports bind to loopback. Protected API routes validate short-lived OIDC access tokens against issuer, audience, and JWKS, and enforce viewer/operator/administrator roles. The IdP is responsible for password handling and user lifecycle; Sentinel does not issue credentials. A Docker socket proxy is enabled only with the `recovery-test` Compose profile; recovery remains disabled unless `SENTINEL_LOCAL_TEST_MODE=true`, and the only application operation is a fixed restart of the allowlisted test container. The proxy remains a privileged host-control boundary and is not suitable for production. The LLM never supplies executable actions.

The Compose database password is read from `.env`; `.env`, databases, and test/build artifacts are ignored. `.env.example` contains placeholders only.

## Development and Tests

### Run locally on Windows without Docker

This mode uses the existing FastAPI control plane, Order API, SQLite, and React/Vite dashboard. It collects real host CPU/memory readings and real Order API request measurements; it does not start Prometheus or enable synthetic failure injection. Open three PowerShell terminals at the repository root.

**Terminal 1 — Order API:**

```powershell
$env:DATABASE_URL = ""
$env:SENTINEL_HOST_ID = "local-windows-dev"
$env:SENTINEL_ENABLE_SIMULATION = "false"
python -m uvicorn order_api:app --app-dir backend --host 127.0.0.1 --port 8001
```

**Terminal 2 — Sentinel API:**

```powershell
$env:DATABASE_URL = "sqlite:///./backend/sentinel.db"
$env:ORDER_API_URL = "http://127.0.0.1:8001"
$env:FRONTEND_URL = "http://127.0.0.1:5173"
$env:SENTINEL_CORS_ORIGINS = "http://127.0.0.1:5173,http://localhost:5173"
$env:SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS = "0"
$env:SENTINEL_OIDC_ISSUER = "<your OIDC issuer URL>"
$env:SENTINEL_OIDC_AUDIENCE = "<your API audience>"
$env:SENTINEL_OIDC_JWKS_URL = "<your OIDC JWKS URL>"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Use the real issuer, audience, and JWKS endpoint from a trusted identity provider. Do not use the placeholders literally. This repository does not ship a configured IdP, browser login, or token issuance endpoint; obtain an access token for the Sentinel API audience through the OAuth/OIDC flow registered by your identity administrator, with the `viewer` role. Paste that access token into the dashboard token field. The frontend sends it in the `Authorization: Bearer` header. Sentinel validates its signature, issuer, audience, expiry and role; it does not accept ID tokens and does not issue tokens. Protected dashboard APIs fail closed when OIDC is not configured. No development authentication bypass is provided. If your organization has not configured a provider and development client/account, the UI and public health endpoint will load, but protected live metrics and detections will remain unavailable. See [docs/SECURITY_ARCHITECTURE.md](docs/SECURITY_ARCHITECTURE.md#local-developer-token-flow).

**Terminal 3 — Frontend:**

```powershell
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000"
npm.cmd --prefix frontend run dev -- --host 127.0.0.1
```

Open the dashboard at <http://127.0.0.1:5173/>. Verify the backend at <http://127.0.0.1:8000/health>, OpenAPI at <http://127.0.0.1:8000/docs>, and Order API health/metrics at <http://127.0.0.1:8001/health> and <http://127.0.0.1:8001/api/metrics>. Dashboard live metrics require the bearer token described above. The default local database path is `backend/sentinel.db`; preserve or back up any existing file before using it. To stop the development services, press Ctrl+C in each terminal.

### Optional native Prometheus on Windows

For real local Prometheus scrapes without Docker, follow [the native Windows Prometheus instructions](docs/PROMETHEUS_INTEGRATION.md#native-windows-setup). They install the official, checksum-verified Prometheus release in your user profile, run the existing system exporter against Windows host resources, and use a separate loopback-only config. Start the system exporter and Prometheus before the Sentinel API. In Terminal 2, set `PROMETHEUS_URL` to `http://127.0.0.1:9090`, `SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS` to `30`, and `SENTINEL_PROMETHEUS_COLLECTION_INTERVAL_SECONDS` to `30` before starting Uvicorn. The default local setup leaves polling disabled when Prometheus is not running. The OpenAPI metrics endpoint is public, so keep these local services bound to loopback.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
python -m pip install -r backend/requirements.txt
python -m backend.ml.download_datasets
python -m backend.ml.inspect_data
python -m backend.ml.preprocess
python -m backend.ml.train
python -m backend.ml.evaluate
python -m backend.ml.advanced_pipeline
python -m pytest -q backend/tests
```

The ML commands download pinned NAB sources to `data/raw/nab/` without overwriting different raw files, produce separate processed streams, train a normal-only CPU model, and evaluate it on a later chronological segment. The trained baseline model refuses replacement unless `--force` is explicitly used. The advanced comparison selects thresholds only on calibration/validation data and writes its challenger under a separate model path; it does not replace the baseline. The application startup migration is schema version 5. Adaptive drift and baseline candidate limitations are documented in [docs/ADAPTIVE_AI_ARCHITECTURE.md](docs/ADAPTIVE_AI_ARCHITECTURE.md); candidates are not activated. See [docs/MODEL_ARCHITECTURE.md](docs/MODEL_ARCHITECTURE.md), [docs/MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md), [docs/FEATURE_ENGINEERING.md](docs/FEATURE_ENGINEERING.md), [docs/FALSE_POSITIVE_REDUCTION.md](docs/FALSE_POSITIVE_REDUCTION.md), [docs/DEPLOYMENT_READINESS.md](docs/DEPLOYMENT_READINESS.md), [docs/FEATURE_MAPPING.md](docs/FEATURE_MAPPING.md), and `results/` for methodology and measured reports. The FastAPI ML/adaptive endpoints are documented in [docs/API_CONTRACT.md](docs/API_CONTRACT.md).

Use the Compose stack for end-to-end simulation and restart tests. See [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) for the click-through and safe failure scenarios, [docs/AI_MODEL.md](docs/AI_MODEL.md) for detector semantics, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the evidence/recovery flow, and [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md) for verified results and gaps.

Shadow telemetry interfaces and limitations are documented in [docs/TELEMETRY_ARCHITECTURE.md](docs/TELEMETRY_ARCHITECTURE.md), [docs/HUMAN_FEEDBACK.md](docs/HUMAN_FEEDBACK.md), and [docs/INCIDENT_EVALUATION.md](docs/INCIDENT_EVALUATION.md). Recovery recommendations do not execute actions. Existing test-container restart behavior remains approval-gated and local-demo-only; it is not production recovery.

Phase 3 setup and operational limits: [implementation record](docs/PHASE3_IMPLEMENTATION.md), [Prometheus integration](docs/PROMETHEUS_INTEGRATION.md), [Docker deployment](docs/DOCKER_DEPLOYMENT.md), [security architecture](docs/SECURITY_ARCHITECTURE.md), [database reliability](docs/DATABASE_RELIABILITY.md), [end-to-end testing](docs/END_TO_END_TESTING.md), [recovery execution](docs/RECOVERY_EXECUTION.md), and [production readiness](docs/PRODUCTION_READINESS.md). Current focused reports: [AI accuracy](docs/AI_ACCURACY_REPORT.md), [performance](docs/PERFORMANCE_REPORT.md), [security](docs/SECURITY_REPORT.md), [recovery engine](docs/RECOVERY_ENGINE.md), [hackathon readiness](docs/HACKATHON_READINESS_REPORT.md), and [known limitations](docs/KNOWN_LIMITATIONS.md).

## Phase 3 Verification Status

Docker Compose, live Prometheus scraping, service restarts, end-to-end failure scenarios, and recovery execution must be verified on a machine with Docker before claiming integration success. This project is not production-ready. See [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md), [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md), and [docs/END_TO_END_TESTING.md](docs/END_TO_END_TESTING.md) for acceptance checks and current limitations.
