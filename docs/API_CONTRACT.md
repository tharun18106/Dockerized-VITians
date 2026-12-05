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
