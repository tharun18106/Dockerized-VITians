# Adaptive AI Architecture

## Current implementation boundary

Adaptive behavior is shadow-only. The existing live detector and advisory CPU Isolation Forest remain authoritative and unchanged. Adaptive components do not alter thresholds, train from predictions, promote a model, authorize incidents, or perform recovery.

```mermaid
flowchart LR
  T[Validated timestamped telemetry] --> A[Existing detector and PSI]
  T --> D[River ADWIN stream monitor]
  D -->|distribution-change event| E[(Persisted drift event and audit)]
  F[OIDC operator-reviewed false-positive feedback] --> B[Candidate median/MAD profiles]
  B -->|versioned, not activated| V[(Adaptive baseline versions)]
  M[Existing model reports] --> S[OIDC-protected adaptive status]
  E --> S
  V --> S
  S --> UI[Adaptive AI and shadow dashboard]
  S -. insufficient validated horizon labels .-> P[Risk prediction unavailable]
```

## Telemetry and drift

Normalized telemetry continues to use the existing `TelemetryObservationRequest`, metric definitions, timestamp/freshness checks, provenance, idempotency key, and shadow scoring path. Every observation carries an explicit `host`, `container`, `service`, or `unknown` scope. River ADWIN receives only finite, non-missing, on-time values in strictly increasing timestamp order, isolated by service, host, scope, source, metric, and unit. Percentages are scaled to 0–1 and nonnegative latency/rate values use `log1p` internally; persisted drift estimates are converted back to the original metric units. It reports distribution drift, not an incident, anomaly label, or failure prediction. Each detected change is saved with the stream identity, source timestamp, detector version, prior/current estimate, and window width, and an audit event records that retraining did not occur.

The ADWIN window state is process-local and resets on restart; detected events are database-persisted. A bounded stream registry prevents unbounded per-series memory growth. Out-of-order, duplicate, delayed, missing, and invalid samples do not update a stream. The adaptive status endpoint also reports Prometheus target health, collector attempts/failures, and per-series source, scope, sample counts, timestamps, and freshness. A missing series remains unavailable rather than being represented as zero.

## Baseline candidates and learning

An operator may request a baseline candidate through `POST /api/adaptive/baselines/candidates`. It uses only finite, on-time telemetry from approved real data sources attached to authenticated human-reviewed `false_positive` feedback. Missing, stale, invalid, synthetic, or incident-confirmed observations are excluded. Profiles are isolated by service, host, scope, source, metric, unit, and explicitly supplied workload profile; no workload identity is inferred when none is verified. A profile requires at least 20 reviewed examples. It summarizes up to the latest 100 observations with rolling median, median absolute deviation (MAD), and EWMA (alpha 0.2), and reports sample timestamps and freshness. The persisted candidate records sample counts, source feedback IDs, version, and `unvalidated_candidate` status. It is not loaded by the current detector or used for operational decisions.

Feedback such as true positives is not converted into ground truth for unreviewed observations. The candidate uses only the explicitly reviewed false-positive examples, and no candidate is automatically promoted or evaluated in-sample. Proper candidate comparison requires chronological validation and a separate untouched future test set.

The installed River library includes Adaptive Random Forest, but the model has **not been trained or evaluated**. The local database currently has no human-feedback rows. When enough trusted labels exist, class balance, label semantics, chronological separation, independent evaluation, model serialization/versioning, and rollback must be designed and tested before enabling online updates. No model update mechanism is active.

## Prediction and evaluation

CPU-pressure, memory-pressure, latency-degradation, request-growth, and error-escalation forecasts are unavailable. Existing NAB CPU metrics are historical, single-series anomaly-detection evidence, not labeled service failure outcomes at 5/15/30-minute horizons. The adaptive status endpoint reports that limitation explicitly. Historical benchmark scores are preserved and shown as historical; no adaptive improvement is claimed.

## Protected API and dashboard

- `GET /api/adaptive/status`: current detector, baseline readiness, ADWIN state, adaptive learner/prediction availability, compact historical evaluation, and Prometheus/telemetry quality; viewer role.
- `GET /api/adaptive/baselines`: persisted unvalidated baseline candidates; viewer role.
- `GET /api/adaptive/drift-events`: persisted ADWIN change events; viewer role.
- `POST /api/adaptive/baselines/candidates`: build a candidate from qualifying human-reviewed examples; operator role. It never activates the candidate.
- Existing `/api/feedback` remains operator-protected and uses the verified OIDC subject for attribution.

The existing Shadow Validation view displays these results. If OIDC is not configured, the protected data remains unavailable; the UI must not substitute synthetic status or telemetry. Drift and candidates cannot authorize recovery. Existing recovery remains disabled outside its isolated, explicitly configured test mode and continues to require human approval. A candidate is created through the operator-only API; the dashboard does not present an activation control.

## Database and dependency

Schema migration version 6 adds explicit scope columns to telemetry observations and drift events, preserving existing records. Version 5 added `adaptive_baseline_versions` and `adaptive_drift_events`. River is pinned in `backend/requirements.txt` for ADWIN; no other package was introduced for this slice.

## Verification and limitations

Unit and API tests cover distribution shift, duplicate/out-of-order/missing inputs, scope/source/workload separation, candidate sample thresholds and robust statistics, freshness, audit persistence, protected roles, and schema migration. These tests use controlled in-memory/test-database inputs, not production metrics. The latest known live environment had native Prometheus targets UP, but the currently edited collector/status code must be restarted and re-verified before this implementation is considered live-verified. OIDC remains unconfigured, so protected dashboard verification requires a trusted provider and viewer token. No reviewed labels exist to form a candidate or evaluate live precision/recall/F1, and no real drift event or controlled load experiment is claimed.
