# Project Sentinel API Contract (Frontend ↔ Backend)

## Track 1 — Target Services & Chaos (`/services`)
- `GET /services/telemetry` -> live metrics, 20-point sparkline `series`, `edges`, `logs`, `fault_catalog`, and `recovery_actions`.
- `POST /services/chaos` -> `{ "fault_type": "cpu_spike | memory_leak | bad_deploy | db_pool_exhaustion | traffic_surge", "service_id"?: string }`
- `POST /services/recover` -> `{ "service_id": string, "action": "restart_service | scale_replicas | flush_cache | rollback_deploy | reset_db_pool" }`
- `POST /services/reset` -> resets all services to healthy baseline.

## Track 2 — Sentinel Detector, Safeguards & Verifier (`/sentinel`)
- `GET /sentinel/state` -> `{ autonomous_mode, stats, incidents, audit_log, knowledge_base }` (SQLite-persisted).
- `POST /sentinel/mode` -> `{ "autonomous_mode": boolean }`
- `POST /sentinel/scan` -> polls telemetry, runs Z-score + threshold anomaly detection, invokes 4-agent AI RCA, auto-executes low-risk remediation (when autonomous), or pauses medium/high-risk actions for human approval.
- `POST /sentinel/incidents/{id}/approve` -> `{ "action"?: string, "service_id"?: string, "approved_by"?: string }` -> executes remediation and runs **Recovery Verification** + MTTR calculation.
- `POST /sentinel/incidents/{id}/reject` -> logs human rejection.
- `GET /sentinel/incidents/{id}/report` -> returns downloadable Markdown + JSON Post-Incident Recovery Report.

## Track 3 — AI Agents (`/ai`)
- `POST /ai/rca` -> runs Observer, Investigator, Predictor/Cost, and Remediator agents directly.

## Core Health
- `GET /health` -> `{ status, service, ai_key_loaded, cloud_provider, cloud_project }`

---

# Sentinel AI API Contract

FastAPI publishes the interactive OpenAPI schema at `/docs`. The dashboard uses polling (5 seconds) for live updates; Prometheus scrapes `/metrics` every 10 seconds. All timestamps are ISO-8601 UTC. Validation failures return FastAPI's structured `422` response; missing records return `404`.

## Health and Telemetry

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health`, `/api/health` | Control-plane availability and local-test-mode flag |
| `GET` | `/api/metrics/current` | Collect and persist a new real telemetry sample, anomaly result, and any incident |
| `GET` | `/api/metrics/history?limit=120` | Read persisted samples (`1..1000`) in chronological order |
| `GET` | `/api/services` | Probe frontend, Order API, and database health |
| `GET` | `/api/logs?limit=50` | Read bounded recent Order API log entries (`1..200`) |
| `GET` | `/metrics` or `/metrics/prometheus` | Prometheus exposition; collection occurs during scrape |

Metric samples include CPU/memory, Order API latency/error/request rate, active requests, restart count when Docker is available, active-probe status/latency, anomaly score/method, detector state, baseline count, and telemetry scope. `host-fallback` is labelled when Docker container stats cannot be read.

## Shadow Telemetry

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/telemetry/observations` | Validate and ingest 1–500 normalized observations |
| `POST` | `/api/telemetry/prometheus` | Ingest explicitly mapped Sentinel Prometheus exposition (up to 1,000,000 characters) |
| `POST` | `/api/telemetry/prometheus/collect` | Query the configured Prometheus API using fixed queries and ingest current observations |
| `POST` | `/api/telemetry/collect/system` | Collect host CPU, memory, disk, disk-I/O and network observations |
| `POST` | `/api/telemetry/collect/order-api` | Collect Order API latency, error, request-rate and availability observations |
| `GET` | `/api/telemetry/shadow?limit=50` | Read persisted, source-linked shadow predictions (`1..500`) |
| `GET` | `/api/telemetry/drift` | Compare prior seven-day metric distributions with the most recent 24 hours |
| `GET` | `/api/adaptive/status` | Read adaptive readiness, current-model status, historical evaluation, Prometheus target health, and per-series source/scope/freshness |
| `GET` | `/api/adaptive/baselines?limit=20` | Read versioned, unvalidated adaptive baseline candidates |
| `GET` | `/api/adaptive/drift-events?limit=50` | Read persisted River ADWIN distribution-change events |
| `POST` | `/api/adaptive/baselines/candidates` | Operator-triggered, inactive candidate profile from at least 20 fresh, reviewed false-positive samples per scoped source/workload profile |
| `POST` | `/api/feedback` | Submit one audited human review for a prediction or referenced missed incident |
| `GET` | `/api/feedback?limit=100` | Read audited feedback (`1..1000`) |
| `GET` | `/api/feedback/export` | Export feedback records as CSV |
| `GET` | `/api/evaluation/events` | Read reviewed-event metrics and explicit unknown pointwise metrics |
| `POST` | `/api/admin/retention/prune` | Administrator-only telemetry retention dry-run or confirmed prune |

Protected routes use `Authorization: Bearer <OIDC access token>` validated against configured issuer, audience, and JWKS URL. The `roles` claim (configurable) must include `viewer`, `operator`, or `administrator`; administrators inherit operator/viewer access and operators inherit viewer access. Missing OIDC configuration fails closed (`503`); missing/invalid/expired tokens return `401`; insufficient role returns `403`. Health and Prometheus scrape exposition remain unauthenticated for internal orchestration. Compose background polling uses fixed PromQL queries to the internal Prometheus service and never accepts query text from a caller.

Telemetry writes, incident investigation, simulations, feedback submission, adaptive baseline candidate creation, and recovery decisions require operator role. Read-only API, shadow, adaptive status/baseline/drift, event, audit and feedback routes require viewer. Retention pruning requires administrator and an explicit `confirm: true`; dry-run is the default. Human identity and role claims come from the verified IdP token, not request-body reviewer names. Shadow predictions never execute recovery. Delayed observations are retained but excluded from live scoring/correlation; missing values are stored without imputation; duplicate natural keys `(service, host, scope, metric, timestamp, source)` are skipped. ADWIN reports normalized distribution drift only, and candidate baselines are never activated automatically. The system does not treat predictions as confirmed incidents. See [ADAPTIVE_AI_ARCHITECTURE.md](ADAPTIVE_AI_ARCHITECTURE.md), [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md), [SHADOW_MODE.md](SHADOW_MODE.md), and [TELEMETRY_ARCHITECTURE.md](TELEMETRY_ARCHITECTURE.md).

## Machine Learning

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/ml/status` | Report model artifact/load state and threshold fallback availability |
| `POST` | `/api/ml/predict` | Validate and score metrics, persist prediction timestamp/source, create and investigate an incident when anomalous |
| `GET` | `/api/ml/evaluation` | Return the held-out public dataset report or `not_evaluated` |
| `GET` | `/api/ml/model-info` | Return feature order, provenance, training metadata, and artifact presence |

Prediction body: `{"metrics": {"cpu_percent": 42.0}, "data_source": "live", "observed_at": "2026-12-05T11:00:00Z"}`. Direct metric keys are also accepted. `observed_at` is optional, timezone-aware, and cannot be in the future. `data_source` is `live` or `simulated`. The pretrained public model is univariate CPU-only; missing CPU never gets fabricated and uses the reported threshold fallback. A successful response includes `is_anomaly`, `model_anomaly`, `anomaly_score` (uncalibrated), `model_status`, `model_version`, `deployment_eligible`, `alert_eligible`, `severity`, `detection_reason`, method, source, timestamp, persisted prediction ID, and an incident ID when created. Model-only findings remain advisory unless metadata approval and performance gates pass; direct configured threshold crossings remain eligible. Invalid metric types, ranges, names, and timestamps return `422`.

## Incidents and Recovery

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/incidents?severity=&status=&service=&limit=100` | Filter persisted incident history |
| `GET` | `/api/incidents/{id}` | Incident evidence and decision state |
| `POST` | `/api/incidents/{id}/investigate` | Correlate recorded metrics/logs; returns validated explanation/evidence |
| `POST` | `/api/incidents/{id}/approve` | Approve the fixed local Order API restart and immediately verify it |
| `POST` | `/api/incidents/{id}/reject` | Record rejection; no restart occurs |
| `GET` | `/api/incidents/{id}/verification` | Read verification state or `{ "outcome": "not_run" }` |
| `GET` | `/api/audit-logs?limit=100` | Read decision, investigation, simulation, and recovery events |

Approval body: `{}` (optional `approved_by` is ignored); the stored approver is the verified OIDC subject. Rejection body: `{ "reason": "why" }`; optional caller-supplied identity labels are ignored. A decision is accepted only once. Recovery is disabled by default and only operates in the isolated local test profile, only for `order-api`, and only when the configured Docker container has the expected Compose service label. Verification outcomes are `successful`, `unsuccessful`, or `inconclusive`; only observed post-action checks can resolve an incident.

## Controlled Simulations

All simulation endpoints require local test mode. They accept `{ "duration_seconds": 8 }` where the value is `1..10`; only one scenario can run at once (`409` if one is active).

| Method | Path | Scenario |
| --- | --- | --- |
| `POST` | `/api/simulations/cpu` | Bounded CPU worker |
| `POST` | `/api/simulations/memory` | 96 MiB temporary allocation |
| `POST` | `/api/simulations/api-failure` | Controlled Order API 503 |
| `POST` | `/api/simulations/latency` | 1.25-second Order API response delay |
| `POST` | `/api/simulations/database-failure` | Controlled database-dependency failure response |

The database scenario simulates an application connection failure; it does not stop or corrupt the PostgreSQL service. The internal Order API administration route is not published by Compose.

## Compatibility Endpoint

`POST /api/analyze` remains for the original starter contract. New incident investigations should use `/api/incidents/{id}/investigate` so explanations are tied to stored evidence.
