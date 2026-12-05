# AI Accuracy Report

**Assessment: FAIL for dependable anomaly classification; advisory-only use remains appropriate.**

## Preserved benchmark

The shipped CPU Isolation Forest's existing chronological evaluation is preserved. Its final segment has already been used for evaluation and is not reused here for threshold selection, retraining, or a new independent test.

| Metric | Existing result |
|---|---:|
| Evaluated observations | 1,210 |
| Anomalous / normal observations | 201 / 1,009 |
| Precision | 0.0793 |
| Recall | 0.2985 |
| F1 | 0.1253 |
| False-positive rate | 0.6908 |
| False-negative rate | 0.7015 |
| Confusion matrix (TN, FP, FN, TP) | 312, 697, 141, 60 |
| PR-AUC / ROC-AUC | Not present in the preserved baseline report |

The source contains 4,032 observations and 402 anomaly labels across two labeled episodes. The final evaluation window contains one episode and has an anomaly fraction of 16.6%; reported train-to-final PSI is 3.88. The existing analysis found no positive labels in calibration or validation and no untouched future test period. Episode-level detection of 1/1 with zero reported delay does not offset the high false-positive rate or establish generalization.

## Correctness review

- The persisted CPU model is univariate and declares `cpu_percent`; its metadata, estimator feature name/count, and current processed training-data digest were checked for consistency.
- Engineered lags and rolling summaries are shifted to use past data; the current CPU observation is the only present-time input. Labels are not input features.
- Missing CPU input follows the existing threshold-fallback path. In the separate seven-feature live detector, missing features previously entered the baseline as zero; the detector now abstains, reports missing fields, and excludes incomplete rows.
- Non-finite, out-of-range, boolean, and non-numeric feature values are rejected by the live detector.

## Changes and claims

No model, algorithm, dataset, artifact, historical evaluation result, or decision threshold was changed in this review. A single `decision_function` result now supplies both the persisted model's anomaly score and equivalent decision, with parity covered by tests. This is an inference efficiency correction, not an accuracy improvement.

No new accuracy improvement is established. Do not promote the model to autonomous alerting or recovery decisions. A new, untouched, chronologically later labeled dataset is required for an independent evaluation.

See [MODEL_EVALUATION.md](MODEL_EVALUATION.md), [MODEL_ARCHITECTURE.md](MODEL_ARCHITECTURE.md), and the unchanged artifacts in `backend/reports/` and `results/` for full methodology and historical candidate comparisons.
