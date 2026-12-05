# ML Deployment Readiness

**Status: not production-ready.**

## Blocking evidence

- The original NAB model has 7.9% precision, 29.9% recall, and 69.1% FPR on its reported holdout.
- The validation/calibration windows contain no anomaly positives, so recall-oriented threshold/model selection cannot be performed without leakage.
- The fixed-policy robust challenger reduces final-segment FPR to 9.4% but has 4.0% precision, 2.0% recall, 2.7% F1, and 98.0% FNR. It is worse on useful detection and remains offline-only.
- The final segment has already been used for baseline evaluation and is not a fresh test. The RF's high final-segment precision is not valid grounds to select it.
- The single CPU-only NAB stream does not validate memory, network, latency, HTTP error, or restart behavior. It also cannot establish real incident root cause.
- Docker/Compose and live recovery were unavailable during this verification. No cloud environment was deployed.

## Required before release

1. Obtain additional representative, independently labeled CPU periods that place positive events in chronological calibration and validation windows.
2. Freeze thresholds and feature definitions before evaluating a new final test period.
3. Demonstrate stable precision, recall, F1, false-positive and false-negative rates across independent entities and time periods; meet the project quality gates (precision/recall >50%, FPR <20%, F1 above baseline).
4. Verify CPU-feature telemetry units, sampling frequency, missing-data behavior, and drift in the actual deployment environment.
5. Configure a production identity provider and restricted access, immutable audit retention, and a production-safe recovery mechanism before treating generated alerts as confirmed production incidents or authorizing recovery.

The API reports trained artifact status separately from deployment eligibility. Model-only predictions remain advisory; human-approved recovery behavior is unchanged.

## Phase 2 shadow-validation blockers

The new telemetry, shadow prediction, feedback, drift and evaluation routes provide a local validation foundation; they do not resolve the blockers above or make Sentinel production-ready.

- Protected routes fail closed until OIDC issuer, audience, and JWKS configuration is provided. Role enforcement is implemented, but no provider has been configured or verified in the Docker deployment.
- The new API/dashboard/database paths have not been verified in Docker Compose or against live external Prometheus, host and Order API collectors in this environment.
- Per-metric median/MAD scoring and fixed guardrails are uncalibrated heuristics. The CPU artifact is based on one NAB host stream and is not known to be calibrated for deployment hosts.
- Event evaluation has no canonical incident episode ground-truth store; sparse feedback cannot support observation-level error rates or representative event generalization.
- Correlation uses a five-minute timestamp window and service grouping; overlapping unrelated events may be combined or one event split. Root cause remains unset.
- Drift PSI and missingness are advisory and have no validated operational thresholds. No automatic retraining/artifact replacement occurs.
- An administrator-only telemetry pruning operation and schema version tracking are implemented. Backup/restore, immutable audit storage, and retention execution/recovery have not been verified operationally.
- SMD and AIOps 2018 were not integrated; see [TELEMETRY_ARCHITECTURE.md](TELEMETRY_ARCHITECTURE.md) for source/license/mapping limitations.
- Recovery recommendations are non-executing. The existing approved restart is a local test-container demo path, not a production-ready recovery integration.

Before any real deployment, configure and verify the IdP, add protected audit storage and backup/restore, verify retention, complete live end-to-end telemetry checks, obtain reviewed incident ground truth across multiple services/time periods, and replace the Docker socket recovery path with a narrowly scoped provider-native action. Tests passing are not a production-readiness claim. See [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md).
