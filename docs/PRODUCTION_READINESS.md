# Production Readiness Assessment

**Status: not production-ready.**

## Implemented foundations

- OIDC RS256 token validation with viewer/operator/administrator role checks and fail-closed configuration.
- Prometheus instrumentation and fixed-query ingestion, normalized telemetry persistence, shadow predictions, incident evidence links, and human feedback.
- Versioned non-destructive schema changes, declared indexes, and an administrator-only explicit telemetry-pruning operation.
- Local-only recovery approval flow with an allowlisted test-container restart path, health checks, and audit records; disabled by default.
- Automated backend checks, Python compilation, and frontend production build are the software-validation criteria.

## Required verification not established

- Docker Compose startup and independent service health checks.
- Live Prometheus target scrape status and ingestion by Sentinel.
- Dashboard refresh from a running stack.
- Service/database restart persistence and tested backup/restore.
- The complete requested set of failure simulations and detection measurements.
- Successful local recovery execution and post-recovery verification.
- A production OIDC provider, key rotation, deployment-specific CORS/network policy, and externally protected audit storage.

## Operational and model blockers

- System exporter readings are container-scoped rather than host-wide.
- The dataset and model limitations in [MODEL_EVALUATION.md](MODEL_EVALUATION.md) remain unchanged. Live shadow output is advisory and does not establish accuracy.
- Sparse human feedback is not verified ground truth and is not used for training.
- Drift thresholds are advisory and do not trigger retraining or artifact replacement.
- Docker socket recovery is not safe for production; use a narrowly scoped provider-native executor instead.
- Backup/restore, immutable audit retention, incident response, and capacity/availability targets need operational ownership and testing.

Do not claim production readiness, model generalization, verified live collection, or successful recovery until the corresponding evidence is collected and reviewed. Passing unit tests or a successful frontend build alone is insufficient.

