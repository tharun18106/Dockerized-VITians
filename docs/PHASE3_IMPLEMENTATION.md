# Phase 3 Implementation Record

## Scope

Phase 3 adds an OIDC-protected API boundary, fixed-query Prometheus collection, a Prometheus exporter for system metrics in its own container, API counters and latency histograms, explicit schema-version tracking, retention pruning, and pre-action health checks for the existing allowlisted local recovery path. It updates the dashboard to send a verified access token and keeps it in memory only.

The change does not replace model artifacts, change historical evaluation metrics, or make Sentinel production-ready. Prometheus, Compose, live telemetry, database restart behavior, and recovery execution must be verified in an environment with Docker before deployment claims are made.

## Implemented

- OIDC RS256 access-token validation checks signature, issuer, audience, required claims, expiration, and a configurable maximum lifetime. Routes require viewer, operator, or administrator roles.
- The Order API exports Prometheus request counters and a latency histogram. A separate exporter reports psutil values scoped to that exporter container.
- Sentinel queries only declared PromQL expressions. Counter-derived rates use Prometheus `rate()`, which accounts for observed counter resets. Query timestamps and service/host labels are retained.
- Normalized telemetry and shadow predictions remain linked by database foreign keys; incident telemetry links are persisted. Retention pruning explicitly unlinks references before pruning old observations while preserving feedback snapshots and audit events.
- Schema versions 1–3 add compatibility columns, incident-evidence linking, and missing metadata indexes without dropping existing records.
- Recovery remains off by default, operator-authorized, restricted to the configured test Order API container, and audited before/after the attempt.

## Verification commands

```powershell
python -m pytest -q backend/tests
python -m compileall -q backend
npm.cmd --prefix frontend run build
git diff --check
docker compose config
docker compose up --build
```

The first four commands are local software checks. The Compose commands require Docker Desktop with Compose v2 and must be run separately to verify the actual services. A passing test/build suite is not evidence that Prometheus scraped a live target or that recovery works.

## Known gaps

- The system exporter sees container-visible resources, not guaranteed host-wide metrics.
- OIDC configuration and a real identity provider have not been verified here.
- Compose startup, live Prometheus scrape/ingestion, dashboard refresh, failure simulations, and restart/recovery behavior remain unverified when Docker is unavailable.
- The Docker socket proxy is a local-test boundary, not a production recovery architecture.
- No production backup/restore or immutable audit-storage workflow has been established.

