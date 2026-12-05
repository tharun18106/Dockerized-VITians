# Known Limitations

## Model and evaluation

- The existing CPU model has precision 0.0793, recall 0.2985, F1 0.1253, FPR 0.6908, and FNR 0.7015 on its preserved 1,210-observation final segment.
- That final segment has already been evaluated. There is no untouched future test period; no new accuracy claim is supported.
- The dataset has two labeled anomaly episodes overall, only one in the reported final segment; calibration and validation contain no positive labels.
- Live seven-feature detector thresholds and its rolling baseline are not calibrated by an independent labeled infrastructure dataset. Model output remains advisory.
- River ADWIN reports distribution changes only; its stream state is process-local and resets on restart. Persisted drift events are not confirmed failures.
- Adaptive baseline candidates need at least 20 on-time human-reviewed false-positive samples per service/host/metric/unit. The current local database has no reviewed feedback, so no candidate exists; candidates are never automatically activated.
- Adaptive Random Forest has not been trained/evaluated, and all 5/15/30-minute risk forecasts remain unavailable until verified labels, chronological validation, an untouched future test set, versioning, and rollback are implemented.

## Telemetry and deployment

- Docker Desktop is not installed in the current workspace, so Compose startup, live Prometheus target health, Sentinel ingestion from a running server, real failure simulation, and service recovery are unverified.
- System exporter measurements are container-scoped, not physical-host utilization.
- Dashboard browser behavior has not been measured. A successful frontend build is not an end-to-end live check.
- Prometheus and dashboard integration tests do not prove source calibration or telemetry completeness in deployment.

## Persistence and security

- Schema and persistence tests use temporary SQLite; PostgreSQL restart/upgrade behavior, production backup/restore, external audit durability, and long-term retention operation are unverified.
- The database audit log is not immutable or tamper-proof.
- OIDC has automated validation tests, but no production identity provider, key rotation, or hosted browser login lifecycle has been verified.
- The local recovery Docker socket proxy is privileged host control. It is not a production recovery design.

## Performance and operations

- Local performance numbers are microbenchmarks. The concurrent smoke test uses in-process ASGI and a health route, not a network server or database-heavy endpoint.
- Normal-sequence live-detector latency remained approximately 209 ms p50 / 284 ms p95 in the measured run because each new normal sample changes the baseline and requires refitting.
- Concurrent production capacity, resource limits under real load, browser responsiveness, and a 24-hour soak have not been tested.
- Real recovery and post-restart verification have not been executed.

See [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md), [TEST_RESULTS.md](TEST_RESULTS.md), and the focused accuracy, performance, security, and recovery reports linked from [README.md](../README.md).
