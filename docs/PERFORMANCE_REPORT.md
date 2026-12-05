# Performance Report

**Measurement context:** Windows development workspace; local process, SQLite, or in-process ASGI test harness as noted. These are microbenchmarks, not deployment capacity guarantees. No production server or container performance was measured.

## Existing before/after measurements

| Workload | Before | After | Notes |
|---|---:|---:|---|
| Persisted model helper, 100 inputs, p50 / p95 | 50.162 / 75.863 ms | 28.246 / 50.419 ms | Exact result digest; one forest decision traversal instead of two |
| Persisted model helper, process CPU for 100 inputs | 4.875 s | 2.828 s | Same input batch |
| Live detector, 35 deterministic normal-sequence inputs, p50 / p95 | 201.836 / 271.481 ms | 208.563 / 284.374 ms | Exact output digest; normal sequence did not improve |
| Live detector, repeated high-CPU input with unchanged baseline, p50 | 197.922 ms with refit forced | 8.153 ms using baseline-revision cache | Exact output digest; first fit is included in after maximum |
| Feedback provenance query, 500 SQLite records, p50 | 575.355 ms using N+1 lookups | 1.774 ms using one join | Returned rows compared equal |
| `POST /api/ml/predict`, 100 sequential test-client requests, p50 / p95 | No before measurement | 31.345 / 64.783 ms | Temporary SQLite; identical inputs yielded one unique result |

The detector still refits when a normal observation changes its rolling baseline. Avoiding that refit would change which observations inform future scoring.

## Concurrent API smoke benchmark

An in-process ASGI harness issued 10 sequential `/health` requests per virtual client, with each group running concurrently. It checked the status and response body for every request. It bypassed TCP, Uvicorn, Docker, authentication, database operations, and Prometheus; the results must not be interpreted as production throughput or API capacity.

| Concurrent virtual clients | Requests | Elapsed | Throughput | p50 / p95 / max latency | Process CPU time | RSS before / after |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 100 | 0.202 s | 496.0 req/s | 16.936 / 35.975 / 51.588 ms | 0.203 s | 193.9 / 195.2 MiB |
| 50 | 500 | 1.600 s | 312.6 req/s | 153.377 / 262.421 / 351.951 ms | 1.594 s | 195.2 / 199.6 MiB |
| 100 | 1,000 | 2.929 s | 341.4 req/s | 253.108 / 500.943 / 585.365 ms | 2.938 s | 199.6 / 201.8 MiB |

The request latencies increased at higher concurrency. RSS is whole-process memory sampled immediately before/after each workload, not per-request memory or a controlled peak. No pre-change concurrent baseline exists, so these results establish neither a before/after improvement nor deployment readiness.

## Dashboard refresh

The frontend avoids overlapping refreshes, polls six live data endpoints every five seconds, and polls supplementary endpoints every 30 seconds. Based on those configured intervals, the steady-state authenticated request count is estimated to decrease from 168 to 88 requests/minute, excluding the initial load. This is not a browser timing measurement.

## Not measured

No network-backed Uvicorn load, database contention, 10/50/100 concurrent production requests, container resource use, browser dashboard load, long-duration soak, or 24-hour stability was measured. Docker is unavailable. Regression/build outcomes are in [TEST_RESULTS.md](TEST_RESULTS.md).
