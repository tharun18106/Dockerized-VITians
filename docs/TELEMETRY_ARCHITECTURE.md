# Telemetry Architecture

## Normalized observation

Each record has service ID, host ID, explicit scope (`host`, `container`, `service`, or `unknown`), canonical metric name, numeric value or explicit missing value, unit, timezone-aware observation timestamp, source, and collection interval. Values must be finite and satisfy metric-specific range/unit validation. IDs and sources are bounded non-empty strings. SQLite/PostgreSQL enforce the natural identity `(service_id, host_id, scope, metric_name, timestamp, data_source)`; repeated observations are counted and skipped. Delayed rows are retained and labeled, not rewritten to ingestion time. Scope and source are included in adaptive baseline and drift stream identity so host and container measurements are never combined.

| Metric | Canonical unit | Validation / interpretation |
|---|---|---|
| CPU utilization | `%` | 0–100; host on the native Windows exporter, exporter-container scope in Compose |
| Memory utilization | `%` | 0–100; `psutil.virtual_memory().percent` is `(total - available) / total * 100`, i.e. memory considered used by psutil, not available memory |
| Disk utilization | `%` | 0–100; exporter container filesystem |
| Disk read/write throughput | `bytes/s` | non-negative; Prometheus rate of exporter-container counters |
| Network receive/transmit throughput | `bytes/s` | non-negative; Prometheus rate of exporter-container counters |
| API response latency | `ms` | non-negative; application instrumentation |
| HTTP error rate | `%` | 0–100 |
| Request rate | `requests/s` | non-negative |
| Service availability | `ratio` | 0–1 |

System counter resets produce a missing rate for that interval rather than a negative throughput. First-sample counter rates are missing until a valid delta exists. No missing value is imputed.

## Adapters and entry points

- System adapter: `psutil` CPU, memory, disk usage and I/O/network byte-rate deltas. In Compose, the dedicated exporter reports resources visible in its container; it is not guaranteed to represent the physical host.
- Application adapter: converts existing Order API request/latency/error counters into normalized application metrics.
- Prometheus adapters: parse explicitly mapped Sentinel exposition and query fixed, predeclared PromQL expressions. Counter-derived rates use `rate()`; query samples retain source-sample timestamps via a paired `timestamp(expression)` query and require `service_id` and `host_id` labels. Unknown exposition families are ignored; arbitrary PromQL is not accepted. An empty query vector remains unavailable; no zero-valued observation is synthesized.
- Normalized API: accepts already-normalized `TelemetryBatch` observations for explicitly instrumented collectors.

On Windows, the host exporter uses `psutil.virtual_memory().percent`. A reading such as 96.7% means psutil estimated that 96.7% of total physical memory was not available to applications; the complementary available-memory estimate includes reclaimable cache/buffers. It is not a container-memory measurement and is not the percentage of memory available. The exact value is time-dependent and must be obtained from a live scrape; the historical 96.7% report is not asserted as a current reading.

Protected routes use verified OIDC access tokens with viewer/operator/administrator roles. Missing issuer, audience, or JWKS configuration fails closed. The dashboard keeps the entered token in memory only. See [SECURITY_ARCHITECTURE.md](./SECURITY_ARCHITECTURE.md) and [SHADOW_MODE.md](./SHADOW_MODE.md).

## Scoring and persistence

The legacy CPU Isolation Forest consumes only CPU utilization, not a joined vector. Non-CPU metrics are scored independently, grouped by service/host/metric/unit, and use the rolling median/MAD of preceding observations after a 20-sample warm-up. Fixed metric guardrails are labeled advisory. A prediction stores its source observation ID, value snapshot, timestamp, detector/model version, score/decision, and explanation. Missing, delayed, warm-up, and unsupported states are persisted as non-anomaly decisions.

The SQLite/PostgreSQL SQLAlchemy schema stores telemetry, predictions, feedback, incident-evidence links, adaptive baseline candidate versions, and drift events. Startup creates missing tables and applies monotonic schema migrations through version 7; v6 added scope to existing observations/events, and v7 updates observation uniqueness to include scope while preserving existing rows. Administrator-only retention pruning defaults to dry-run, requires at least 30 days when enabled, preserves feedback snapshots and incidents, and removes expired telemetry/predictions and their links. Backup/restore and immutable audit retention remain operational blockers; see [DATABASE_RELIABILITY.md](./DATABASE_RELIABILITY.md).

River ADWIN also receives finite, fresh, strictly ordered normalized observations in per-service/host/scope/source/metric/unit streams. Drift is a distribution-change signal, not a failure classifier and never triggers retraining. Detected events and audit records are persisted, while ADWIN window state is process-local. Operator-requested candidate baselines use only on-time samples linked to human-reviewed false-positive feedback and require at least 20 samples per service/host/scope/source/metric/unit/workload profile. They report rolling median, MAD, EWMA, source timestamps, and freshness, but remain unvalidated and inactive. See [ADAPTIVE_AI_ARCHITECTURE.md](./ADAPTIVE_AI_ARCHITECTURE.md).

## Public dataset investigation (not integrated)

The Sentinel research benchmark remains NAB, separate from live telemetry. No external infrastructure dataset has been downloaded or mapped into the online stream.

- **SMD (Server Machine Dataset):** the [official OmniAnomaly repository](https://github.com/NetManAIOps/OmniAnomaly) describes 28 machines and 38 anonymized dimensions, with train/test series and point labels/interpretation labels. Its [dataset license file](https://github.com/NetManAIOps/OmniAnomaly/blob/master/ServerMachineDataset/LICENSE) identifies MIT. The dimensions do not provide Sentinel metric names/units or a verified service/host mapping; sampling and label semantics are not interchangeable with Sentinel incident labels. It is a useful offline multivariate research benchmark only after protocol and feature alignment are independently established. In particular, do not adopt any test-set-based threshold/model selection.
- **AIOps 2018 KPI anomaly data:** the [official competition repository](https://github.com/NetManAIOps/KPI-Anomaly-Detection) describes KPI time series and provides data/ground-truth assets. The repository code license does not by itself establish the data assets' redistribution/use license, and the available repository description does not establish a reliable unit, collection interval, or label-to-Sentinel-incident mapping for each series. The assets were not downloaded. Verify the dataset-specific terms, schema, timestamp cadence, and label protocol before any use.

Neither dataset is considered validated for Sentinel cloud telemetry, and neither contributes to online scoring or training.
