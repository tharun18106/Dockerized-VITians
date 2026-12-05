# Sentinel Model Architecture

## Current runtime

- The existing seven-metric `AnomalyDetector` retains its independent rolling baseline and fixed safety thresholds. Missing/non-finite/out-of-range features are not converted to zero; incomplete observations abstain from model scoring and are not added to the baseline. Its fitted forest is reused while the baseline is unchanged, and inference is serialized to protect the mutable rolling state.
- The pinned NAB StandardScaler + Isolation Forest artifact remains loadable for CPU-only advisory scoring. Its metadata feature names/count are checked against the loaded estimator, and artifact/metadata file changes invalidate the in-process cache. A single `decision_function` result supplies both score and the equivalent Isolation Forest decision, avoiding duplicate tree traversal. It is not permitted to create a model-only incident until explicit metadata and quality gates approve deployment. Direct threshold crossings remain eligible and are distinguished in the response.
- Every `/api/ml/predict` result is validated, timestamped, source-labeled, and persisted with model version. Threshold or approved model alerts are deduplicated into an incident, which receives deterministic evidence-based investigation. No LLM output can execute recovery.
- The time-series challenger is deliberately **not connected to live alerting**. It uses multi-step causal features and persistence/hysteresis; the observed validation labels have no positive events, so the selected threshold cannot establish recall or satisfy readiness.
- The normalized telemetry shadow path is separate from the historical model evaluation. It records source-linked predictions; only CPU uses the CPU-only NAB artifact interface, while each other metric has a separate experimental median/MAD scorer after warm-up. These scores are advisory and do not replace the live seven-feature detector or make a model eligible for deployment.
- Drift and human-review feedback are monitoring/evaluation surfaces only. No feedback is automatically used for training, and drift cannot retrain or replace model artifacts. See [SHADOW_MODE.md](SHADOW_MODE.md), [TELEMETRY_ARCHITECTURE.md](TELEMETRY_ARCHITECTURE.md), [HUMAN_FEEDBACK.md](HUMAN_FEEDBACK.md), and [INCIDENT_EVALUATION.md](INCIDENT_EVALUATION.md).

## Offline challenger

`backend/ml/features.py` creates CPU lags, trailing statistics, trend/EMA features, robust rolling median/MAD deviation, and contextual indicators. Window summaries are shifted so they use only historical measurements; current CPU is the only present-time observation. No label is an input feature.

`backend/ml/advanced_pipeline.py` compares 23 candidates: Isolation Forest grids across three feature groups, two tree counts and three contamination assumptions; novelty Local Outlier Factor at two neighbor counts; class-weighted Random Forest with two feature groups; and rolling median/MAD. XGBoost is optional and is only fitted when installed.

Data is split chronologically: first 50% training, 50–60% calibration, 60–70% validation, final 30% comparison. Unsupervised models fit only normal-labeled training rows; Random Forest uses labels only from the training window. Threshold profiles are calibrated on the calibration window. A 2-of-3 persistence rule activates; three consecutive scores below the lower hysteresis threshold resolve. `HIGH` severity also requires observed CPU >=85%, rather than an arbitrary combination of model scores.

Model-only alert eligibility additionally requires explicit model metadata approval and performance gates: precision >50%, recall >50%, and FPR <20%. The existing baseline and current challenger fail those gates.
