# Local Demo Guide

## Start

1. Copy `.env.example` to `.env` and set a local-only `POSTGRES_PASSWORD` using letters, digits, or underscores. Optionally set `GEMINI_API_KEY` for generated explanations.
2. Run `docker compose up --build` from the repository root.
3. Open `http://localhost:5173`; confirm the control API, Order API, and database are healthy. Prometheus is available at `http://localhost:9090`.
4. Allow at least 30 normal samples for model training. The dashboard reports actual baseline count and stays in threshold fallback until then.

## Demonstrate

1. Start one bounded failure injection from the dashboard. Select 3-10 seconds. A second injection is rejected while one is active.
2. Watch the live probe metrics update and select the incident created from the observed API/resource signal.
3. Run investigation and review the recorded metrics, detector method, explanation, evidence, and recent application logs.
4. Reject recovery once to demonstrate that the decision is audited and no action runs. Use a fresh incident for the approval path.
5. Enter the operator name and approve the Order API restart. Review the observed health check and before/after metrics; an incident is resolved only on successful verification.
6. Review decisions and recovery events in History & audit.

CPU and memory injections run only in the Order API container, which has Compose limits (0.75 CPU and 384 MiB). The memory test allocates at most 96 MiB and all injections expire within 10 seconds. Database failure is simulated at the Order API dependency boundary; it does not stop or modify Postgres. Never expose the local Docker socket proxy or local-test-mode API outside this trusted demo machine.

## Adaptive AI verification

The Shadow Validation view includes the adaptive readiness panel. Use a configured OIDC operator token and actual normalized telemetry to review samples; do not generate simulated samples as production evidence. River ADWIN updates only for fresh, ordered, valid observations and records distribution drift without labeling a failure. The drift monitor state is process-local, while event records are persisted.

An operator can request `POST /api/adaptive/baselines/candidates` only after at least 20 on-time human-reviewed false-positive examples exist for an identical service/host/metric/unit profile. The API returns an inactive, unvalidated median/MAD candidate and writes an audit event. It does not evaluate or promote it. The checked-in demo database currently has no human feedback records, so this workflow is unavailable until real reviews have accumulated. The model's existing benchmark numbers are historical and are not an adaptive before/after comparison. Risk predictions remain unavailable.

For deterministic adaptive unit coverage without claiming live infrastructure evidence, run `python -m pytest -q backend/tests/test_adaptive.py backend/tests/test_api.py backend/tests/test_auth.py backend/tests/test_database_migrations.py`. The test stream is controlled test input only.

## Teardown

Use `docker compose down` to stop services. `docker compose down -v` also deletes persisted local database and Prometheus history.