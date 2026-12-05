# Sentinel Shadow Mode

## Contract

Shadow telemetry is a separate, advisory ingestion path. It records a normalized observation and one source-linked `ShadowPrediction` per accepted observation. CPU observations use the existing CPU-only NAB Isolation Forest/fallback interface; other metric types use a separate same-metric/service/host rolling median/MAD score after 20 prior valid samples. Feature types are never concatenated into a shared model vector. These per-metric rules are experimental and have not been calibrated on Sentinel production traffic.

Shadow predictions never open recovery actions. A detector decision is not a confirmed incident. When an advisory fixed rule or per-metric robust threshold crosses, the system may open/update one correlated review incident containing the original observation evidence; its root cause remains unset and its status does not mean human confirmation. Evidence for the same service/kind is grouped only when timestamps are within the configured five-minute correlation window. Shadow anomaly samples are retained even when incident creation is suppressed.

## Write authorization

Telemetry writes, incident investigation, simulations, feedback submission, and recovery decisions require an OIDC access token with the operator role. Read-only routes require viewer; retention pruning requires administrator. Tokens are verified against the configured issuer, audience, JWKS endpoint, and roles claim. Protected routes fail closed when OIDC configuration is missing. Request-body reviewer/approver labels are ignored; the verified subject is recorded for attribution.

The dashboard accepts an access token in memory for the current page session and does not save it to browser storage. This is not a hosted login flow. The identity provider must handle user authentication, password security, MFA, issuance, and refresh. See [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md) for deployment boundaries.

## Collector cadence and handling

- One batch accepts 1–500 observations; the Prometheus exposition endpoint is limited to 1,000,000 characters.
- Timestamp must be timezone-aware and not in the future. Values must be finite and within the metric's range/unit contract.
- Missing values are stored as explicit gaps; no imputation is done.
- A value older than `max(60 seconds, 2 × collection interval)` is marked delayed and retained, but is suppressed from live scoring/correlation.
- Natural-key duplicates (service, host, metric, timestamp, source) are skipped idempotently and counted.
- Source observations and detector/model versions are stored with prediction explanation and original data. Keep raw source provenance when exporting.

The CPU Isolation Forest was trained on one public AWS CPU series. Matching percent units are not proof that its score is calibrated for another host or service; all CPU scores remain advisory. Per-metric median/MAD rules are separate independent signal checks, not validated replacement models.

## Evaluation and rollout

Human feedback is evaluation-only and is never automatically added to training. Event metrics only use reviewed event records; pointwise precision/recall/FPR/FNR/PR-AUC remain unknown without exhaustive point labels. Drift never retrains or replaces an artifact. Preserve the existing baseline and challenger artifacts; any candidate replacement requires offline review, approval, a frozen evaluation protocol, and independent representative test evidence.

## Local API usage

Example request (replace IDs and timestamp with an authorized collector's current UTC values):

```json
{
  "observations": [{
    "service_id": "orders",
    "host_id": "node-a",
    "metric_name": "cpu_utilization",
    "metric_value": 62.4,
    "unit": "%",
    "timestamp": "<current UTC timestamp>",
    "data_source": "system",
    "collection_interval_seconds": 10
  }]
}
```

Use `/api/telemetry/shadow`, `/api/telemetry/drift`, and `/api/evaluation/events` for read-only inspection. Never commit tokens or paste them into source files.
