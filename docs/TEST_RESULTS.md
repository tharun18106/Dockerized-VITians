# Verification Record

Latest run: accuracy/stability/performance review in the current Windows workspace.

## Accuracy, Stability, and Performance Review

The existing model artifact, metadata, training-data digest, feature mapping, and evaluation reports were inspected. The artifact metadata declares `cpu_percent`; its serialized pipeline exposes the same feature and one input dimension, and the hash of the current processed training CSV matches the artifact metadata. The existing evaluation report is retained unchanged. Its final segment was already evaluated, so it was not re-evaluated, used for threshold selection, or treated as a fresh test.

| Existing reported CPU benchmark (1210 later observations) | Value |
|---|---:|
| Anomalous / normal observations | 201 / 1009 |
| Precision / recall / F1 | 0.0793 / 0.2985 / 0.1253 |
| FPR / FNR | 0.6908 / 0.7015 |
| Confusion matrix (TN, FP, FN, TP) | 312, 697, 141, 60 |
| Labeled episode detection | 1/1; reported delay 0 seconds |
| PR-AUC | Not present in the preserved baseline report; not recomputed on the already-used final segment |

This is one univariate CPU stream, not a live-service metric. The source has 4,032 points and 402 anomaly labels overall, with two episodes; the held-out baseline period has one episode. The final-window anomaly fraction is 16.6%, and training-to-final PSI is 3.88. The existing analysis found zero positive labels in calibration and validation and no untouched future test. This limits threshold choice and generalization evidence; the lower challenger FPR is not an overall improvement. The existing walk-forward results remain unchanged and show only one positive assessment fold/episode. No model or historical score was changed, and no new accuracy claim is made.

Static feature review and existing causality tests found that engineered windows/lagged summaries use only past observations plus the current CPU value. Preprocessing enforces chronological separation and excludes training-window anomaly labels; the shipped CPU model is univariate, so its runtime feature mapping matches the artifact. Missing CPU input already selects the documented threshold fallback. The separate live seven-feature detector had a concrete defect: missing values were zero-filled, allowing incomplete samples to look normal and enter its baseline. It now abstains, reports missing features, and does not add incomplete data to training. Invalid ranges/non-finite values fail explicitly.

### Local microbenchmarks (same workstation; not production capacity claims)

| Path and repeated input | Before | After | Output comparison |
|---|---:|---:|---|
| Persisted model helper, 100 CPU inputs; p50 / p95 | 50.162 / 75.863 ms | 28.246 / 50.419 ms | Exact result digest match |
| Persisted model helper, process CPU for 100 inputs | 4.875 s | 2.828 s | One decision traversal replaces separate `predict` and `decision_function` traversals |
| Live detector, 35 deterministic normal-sequence inputs; p50 / p95 | 201.836 / 271.481 ms | 208.563 / 284.374 ms | Exact result digest match; no normal-sequence latency gain |
| Live detector, repeated unchanged high-CPU input; p50 / p95 | 197.922 / 305.625 ms with legacy refit forced | 8.153 / 11.484 ms with baseline-revision cache | Exact result digest match; max after 152.372 ms includes first fit |
| Feedback provenance query, 500 SQLite records; p50 / max of 5 runs | 575.355 / 805.162 ms (N+1 lookups) | 1.774 / 4.125 ms (one outer-join query) | Returned rows compared equal |
| `POST /api/ml/predict`, 100 test-client requests with temporary SQLite; p50 / p95 / max | Not measured before | 31.345 / 64.783 / 82.452 ms | 100 rows persisted; one unique prediction result |

The live detector still fits the forest for each normal observation that changes its rolling baseline; avoiding that would alter which history informs the next prediction. Its normal-sequence latency remains a measured limitation. The repeated-alert cache only avoids identical refits when the baseline has not changed. The SQLite query benchmark uses generated local test rows, not deployment data.

An in-process ASGI smoke test issued 100, 500, and 1,000 successful `/health` calls at 10, 50, and 100 concurrent virtual clients, respectively. Their p50/p95 latencies were 16.936/35.975 ms, 153.377/262.421 ms, and 253.108/500.943 ms. It bypassed TCP, Uvicorn, authentication, database, Prometheus, and Docker; it is not a network/server capacity result. Browser load time, concurrent database-backed HTTP load, container resource use, and 24-hour soak behavior were not measured. See [PERFORMANCE_REPORT.md](PERFORMANCE_REPORT.md).

The dashboard still polls live signals every five seconds, but supplementary evaluation/audit/metadata routes now poll every 30 seconds and overlapping refreshes are suppressed. With an OIDC token, the steady-state request count is reduced from 168 to 88 requests/minute (excluding the one initial refresh); these are configured client intervals, not a browser/network performance measurement.

## Phase 3 Software Verification

Latest local validation after the authentication, Prometheus adapters, schema migration, retention, recovery-gate, and dashboard changes:

- `python -m pytest -q backend/tests`: **66 passed on each of two consecutive runs**. Coverage includes OIDC signature/claim/role validation, fixed Prometheus query mapping, v1–v3 migration and index creation, retention with feedback/incident preservation, telemetry/shadow persistence, correlation, drift, recovery restrictions, and explicit upstream log errors.
- `npm.cmd --prefix frontend run build`: **passed**.
- `python -m compileall -q backend`: **passed**.
- `docker-compose.yml` and `infrastructure/prometheus/prometheus.yml`: parsed successfully with PyYAML.
- `git diff --check`: **passed**.
- Pytest emitted 15 upstream Starlette/AnyIO and Matplotlib/Pyparsing deprecation warnings; no test failures.

Docker CLI is unavailable in this environment. Therefore Compose startup, live Prometheus scraping, Sentinel ingestion from a running Prometheus server, container/service restarts, actual host telemetry, failure simulations, and real recovery execution are **not verified**. Tests use local test clients, mocked Prometheus/Docker interfaces, and temporary SQLite databases. Tests establish software behavior, not telemetry calibration, model accuracy, or production readiness. See [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md).

| Acceptance area | Result |
|---|---|
| Regression tests, repeated | **PASS** — 66 tests on each of two runs |
| Frontend production build | **PASS** |
| Python compilation, Compose YAML, whitespace validation | **PASS** |
| Existing accuracy | **FAIL / unchanged** — baseline quality remains weak; no accuracy improvement claimed |
| Live Prometheus / Compose / live dashboard | **BLOCKED** — Docker unavailable; browser not measured |
| Database migration and unit-level persistence | **PASS** — automated SQLite migration/persistence coverage |
| Production PostgreSQL persistence / restart durability | **NOT TESTED** |
| Authentication, authorization, recovery safeguards | **PASS** in automated tests; live deployment not tested |
| Actual recovery execution / post-recovery health | **BLOCKED** — isolated Docker environment unavailable |
| In-process ASGI smoke at 10/50/100 virtual clients | **PASS** — bounded health checks; not a network/server capacity test |
| Production-style concurrent load, container resource use, 24-hour stability | **NOT TESTED** |
| Hackathon demonstration readiness | **BLOCKED** for a real infrastructure demonstration until Compose, live scraping, and recovery checks run in Docker |

## Phase 2 Shadow Telemetry Verification (historical)

The earlier phase-2 validation recorded 45 backend tests passing plus frontend build, compilation, and whitespace checks. Its Docker and live collector limitations remain; see the phase-3 verification above for the latest software checks.

## Passed

- `python -m pytest -q backend/tests`: **30 passed**. Covers causal feature generation, chronological split boundaries, walk-forward fold order, validation-only operating thresholds, PR-AUC availability, score windowing, persistence/hysteresis, model training/loading/inference/fallback, invalid/missing metrics and timestamps, dataset download protections/preprocessing/labels, prediction persistence and advisory alert gating, live metric persistence, audit/rejection, disabled-by-default recovery/simulation, allowlisted mocked restart/verification, wrong-container rejection, and bounded simulation inputs.
- `npm.cmd --prefix frontend run build`: **passed**. Production output is split into the application bundle (~237 kB), chart bundle (~423 kB), and icon bundle (~20 kB); no oversized chunk warning.
- Python compilation and `git diff --check`: **passed**.
- Public-data pipeline: downloaded and SHA-256 verified three NAB streams plus labels/license; inspection and preprocessing completed; trained the pinned CPU Isolation Forest and generated its evaluation reports.
- Advanced comparison: **23 candidates** trained/evaluated chronologically; thresholds were selected without final-period labels; a separate robust challenger artifact and `results/` reports were generated. It remains advisory and is not connected to runtime alerting.
- Walk-forward comparison: six chronological assessment folds using identical periods for fold-fitted Isolation Forest, the robust median/MAD challenger, and a rolling mean/std statistical baseline. Existing baseline/challenger reports were reproduced and matched without modifying them; new outputs are in `results/walk_forward_evaluation.json`.
- Dataset downloader rerun: **passed idempotence check**; original bytes and recorded download date were unchanged.

## Not Verified Here

- Docker Compose startup, Prometheus scraping against live containers, and real Docker restart: Docker/Docker Compose are not installed or available on PATH. Recovery tests use a mocked Docker SDK and do not claim a real restart.
- Five end-to-end injections through the Compose dashboard: API validation/activation and bounded simulation paths are unit-tested; actual resource/HTTP observations require Docker Compose.
- RCA accuracy, recovery rate, and MTTR: no labeled integration run or ground-truth RCA/recovery dataset is available.
- Cloud deployment: not performed or verified; see [CLOUD_DEPLOYMENT.md](CLOUD_DEPLOYMENT.md).

## Baseline and Challenger Evaluation

The original CPU model baseline was reproduced separately and matched its recorded results: precision **0.0793**, recall **0.2985**, F1 **0.1253**, false-positive rate **0.6908**, FNR **0.7015**, accuracy **0.3074**. Confusion matrix (actual rows, predicted columns): `[[312, 697], [141, 60]]`.

The advanced pipeline trained 23 candidates. Calibration (50–60%) and validation (60–70%) both have zero anomaly labels, so they cannot support recall/precision threshold selection. It selected a conservative rolling median/MAD policy by later-normal false-positive rate and simplicity; it achieved **0.0942 FPR** but only **0.0404 precision**, **0.0199 recall**, **0.0267 F1**, and **0.9801 FNR** on the final 30% period (matrix `[[914, 95], [197, 4]]`). Relative to baseline, FPR fell 86.4%, while precision, recall and F1 declined and FNR increased. Only the provisional FPR target was met; this is **not an overall improvement**.

The final segment was already evaluated for the baseline and is not a genuinely fresh untouched test. Challenger parameters and thresholds were not selected using its labels. A descriptive class-weighted Random Forest comparison on that same final segment scored precision 0.9787, recall 0.4577, F1 0.6237 and FPR 0.0020, but validation had no anomaly positives; this result was not used for selection or deployment. PSI from train to final is 3.88, indicating severe distribution shift. See [MODEL_EVALUATION.md](MODEL_EVALUATION.md) and the machine-readable `results/` reports. Public data results are separate from synthetic unit tests and live Docker telemetry.

## Walk-Forward Follow-Up

The new out-of-fold assessment covers 2,420 rows from 40% through 100%; six identical chronological blocks are used for each model. Thresholds are chosen only from each preceding validation block, maximizing stateful F1 when positive labels exist, and using the validation-score 99th percentile when they do not. This is retrospective validation, not a new independent test: only one assessment fold has positives, comprising one anomaly episode, and the final observations were previously evaluated.

| Model | Accuracy | Precision | Recall | F1 | FPR | FNR | PR-AUC (average precision) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Isolation Forest (refit per fold) | 0.6161 | 0.1086 | 0.5025 | 0.1786 | 0.3736 | 0.4975 | 0.1747 |
| Robust median/MAD challenger | 0.6504 | 0.0061 | 0.0199 | 0.0094 | 0.2925 | 0.9801 | 0.0979 |
| Rolling mean/std statistical baseline | 0.6731 | 0.0050 | 0.0149 | 0.0075 | 0.2672 | 0.9851 | 0.0837 |

The challenger reduces FPR relative to the fold-fitted Isolation Forest but misses 197/201 anomaly-labeled observations versus 100/201 for Isolation Forest. No genuine improvement is established; the model remains advisory. Only one assessment fold has positives (about 49.9% prevalence within that fold); the other five have none. PSI versus the first 30% rises to 12.43 and 11.65 in the final two deciles. No untouched future period is available because this source ends on 2014-02-28 and both labeled episodes have already been seen. The report contains the per-fold thresholds, metrics, and period drift. See [MODEL_EVALUATION.md](MODEL_EVALUATION.md).

The tests emitted upstream Starlette/AnyIO and Matplotlib/Pyparsing deprecation warnings; tests passed.
