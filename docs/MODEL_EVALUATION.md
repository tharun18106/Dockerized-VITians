# Model Evaluation Record

## Baseline reproduction

The original `backend/models/nab_cpu_isolation_forest.joblib` was loaded without replacement and evaluated on the same recorded later NAB period. The reproduced results match the existing report:

| Model | Precision | Recall | F1 | FPR | FNR | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original StandardScaler + Isolation Forest | 0.0793 | 0.2985 | 0.1253 | 0.6908 | 0.7015 | 0.3074 |

Baseline confusion matrix (actual rows, predicted columns): `[[312, 697], [141, 60]]`. Reproduction is stored separately in `results/baseline_reproduction/`; `results/baseline_metrics.json` preserves the reproduced summary. The original model and `backend/reports/evaluation_report.json` were not overwritten.

## Split and limitation

The CPU source has 4,032 five-minute observations. The chronological first 50% includes 201 anomaly-labeled rows; calibration (50–60%) and validation (60–70%) contain **zero** anomaly rows; the final 30% contains 201 anomaly-labeled rows. Therefore calibration can bound false alarms, but cannot calibrate sensitivity or choose a recall-maximizing threshold. The final segment was previously evaluated for the baseline, so it is not honestly described as a fresh untouched test. Challenger parameters and thresholds were not selected using its labels.

## Fixed-policy challenger result

Selection used only the later-normal validation false-positive rate at the conservative threshold, then fewer features and Isolation Forest as tie-breakers. The selected candidate is `RobustRollingMedianMAD(window=20)`, with thresholds from the calibration score quantiles, 2-of-3 activation, and 3-below-lower resolution.

| Model | Precision | Recall | F1 | FPR | FNR | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Challenger fixed policy | 0.0404 | 0.0199 | 0.0267 | 0.0942 | 0.9801 | 0.7587 |

Confusion matrix: `[[914, 95], [197, 4]]`. Relative to baseline, FPR fell by 86.4%, but precision fell by 0.0389, recall fell by 0.2786, F1 fell by 0.0986, and FNR rose by 0.2786. Only the provisional FPR target (<20%) was met. This is **not an overall improvement** and is not production-ready.

The policy produced 99 positive predictions versus 757 for the original baseline: false positives fell from 697 to 95, but true positives also fell from 60 to 4 (a 93.3% drop). Because detections fell more than false alarms, precision dropped from 7.9% to 4.0%; recall fell as false negatives rose from 141 to 197, and the F1 harmonic mean fell accordingly. The challenger used a conservative score quantile plus persistence/hysteresis, while the historical Isolation Forest baseline used its native `predict` cutoff, so this historical difference reflects both model and decision-policy changes. The validation window had no positives and the candidate was selected on false-alarm rate, not recall or F1. Changes in CPU level/variance and sparse, contiguous anomaly labels further limit score separation.

The final-segment comparison also reports the class-weighted Random Forest (`all` features) at precision 0.9787, recall 0.4577, F1 0.6237, FPR 0.0020, FNR 0.5423. This is a descriptive result on the already-used final segment; it was not used to select or deploy the model. Validation has no positives, and the final segment is not fresh, so it cannot justify a production choice.

## Distribution shift and explanations

Training CPU mean/std are about 45.52/3.74%; final period mean/std are 38.82/2.21%. PSI using training-derived bins is 3.88 for the final period, signaling substantial distribution shift. Nab labels mark anomalous windows, not confirmed service failures or root causes. None of these metrics represents live telemetry, RCA accuracy, or recovery success.

Detailed JSON outputs are under `results/`: `baseline_metrics.json`, `model_comparison.json`, `final_evaluation.json`, `classification_report.json`, `confusion_matrix.json`, `threshold_analysis.json`, `feature_importance.json`, `drift_analysis.json`, `validation_results.json`, and the follow-up [walk_forward_evaluation.json](../results/walk_forward_evaluation.json). Run `python -m backend.ml.walk_forward` to reproduce it. The command refuses to overwrite an existing report; use `python -m backend.ml.walk_forward --output results/walk_forward_repeat.json` for a repeat run.

## Walk-forward follow-up

The follow-up report reproduces the original Isolation Forest and robust challenger confusion matrices and precision/recall/F1/FPR values from their existing artifacts. Both reproductions match the prior reports; those original reports and model files were left unchanged. This reproduction is traceability, not a fresh test.

The walk-forward comparison uses six identical, sequential 10% assessment periods from 40% to the end of the source. Each model sees the same expanding training prefix, the immediately preceding 10% validation period, and the next 10% assessment period. The fold-specific Isolation Forest uses the original 300-tree, 0.02-contamination settings and is refit on prior normal-labeled rows only. The challenger is its existing causal 20-observation rolling median/MAD scoring recipe. The statistical baseline is a 60-observation rolling mean/std z-score. All use the same hysteresis policy.

Threshold selection uses validation data only: maximize stateful F1 when validation has positive labels, with precision and then a higher threshold as tie-breakers. If validation has no positives, recall cannot be optimized; the threshold falls back to the validation score's 99th percentile, and the lower hysteresis threshold is its 90th percentile. Threshold decisions are not selected from the assessment labels. PR-AUC is reported only where positives exist; pooled out-of-fold PR-AUC uses within-fold validation score ranks because raw scores have different scales across refits.

| Walk-forward model | Accuracy | Precision | Recall | F1 | FPR | FNR | PR-AUC (average precision) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Isolation Forest (refit per fold) | 0.6161 | 0.1086 | 0.5025 | 0.1786 | 0.3736 | 0.4975 | 0.1747 |
| Robust median/MAD challenger | 0.6504 | 0.0061 | 0.0199 | 0.0094 | 0.2925 | 0.9801 | 0.0979 |
| Rolling mean/std statistical baseline | 0.6731 | 0.0050 | 0.0149 | 0.0075 | 0.2672 | 0.9851 | 0.0837 |

The statistical baseline has the highest accuracy but the lowest recall/F1 among these models; accuracy is therefore descriptive only and was not a selection objective.

These are retrospective out-of-fold point metrics over 2,420 rows (201 anomalous, 8.3% prevalence). Only **one of six assessment folds** contains any positive labels, and those positives are one contiguous episode. The challenger reduced FPR versus the refit Isolation Forest by about 8.1 percentage points, but it detected only 4 of 201 anomaly-labeled observations versus 101 for Isolation Forest; its F1 and PR-AUC were lower. This continues the false-alarm/recall trade-off; it does not establish a challenger improvement. The high pointwise alert burden and single-series, single-episode evidence make all model comparisons too weak for deployment claims.

## Adaptive implementation status

The adaptive slice adds River ADWIN only for advisory distribution-change monitoring, plus operator-requested, unvalidated robust-baseline candidates from human-reviewed false-positive examples. It has not been evaluated against the historical test segment and is not promoted into the operational detector. The current local database has no human feedback records, so it has no adaptive baseline candidate and no training-ready examples. River Adaptive Random Forest is available in the dependency but has not been trained or evaluated. No adaptive precision, recall, F1, FPR, FNR, lead-time, or risk-prediction result is available; none is inferred from the existing NAB anomaly labels.

Threshold behavior explains much of the trade-off. The previously selected conservative challenger threshold came from normal-only calibration scores and was selected for low false-alarm behavior while its validation period had no positives. In walk-forward fold 4 (the only assessment fold with positives), the preceding validation fold also had no anomalies, so the 99th-percentile score rule was used. The robust score's fold PR-AUC was 0.4742, below the fold's anomaly prevalence of 0.4988; it does not show useful ranking over the prevalence baseline. The selected threshold plus persistence/hysteresis generated only 4 true positives and 197 false negatives. The alert policy therefore operated at a point with very low recall; continuous-score ranking does not make that operating point acceptable.

The source is 4,032 observations from 2014-02-14 through 2014-02-28 and contains only two labeled episodes. The later episode and final period have already appeared in earlier evaluation reports. Across walk-forward assessment, the anomaly prevalence is 8.3%, but all positives are concentrated in one of six folds (about 49.9% prevalence inside that event fold); the other five folds contain none. This clustering and imbalance make accuracy and pooled point metrics especially easy to misread. There are no subsequent observations to reserve as an untouched future test, so this walk-forward analysis is **not** an independent final evaluation. The period-by-period PSI in the new report rises to 12.43 and 11.65 for the final two deciles relative to the first 30%, consistent with strong chronological distribution shift.

Static feature review found no temporal leakage in `features.py`: rolling/expanding references and EMA use prior observations, while current-point changes and deviations use only current and past telemetry. Fold scalers and model fitting are restricted to prior training data. Threshold labels from validation are used only for threshold choice; assessment labels are used only for reported metrics. The small number of episodes still makes threshold and generalization estimates unstable.

No model has demonstrated a genuine, independently validated improvement. Keep model-generated alerts advisory. Deployment blockers include an untouched representative future test, more independent anomaly episodes and service entities, threshold objectives that explicitly price false alerts against missed incidents, and live shadow-mode validation with human review.

## Live shadow telemetry is not historical model accuracy

The Phase 2 telemetry API stores source-linked per-observation shadow decisions and separate human feedback. It does not revise any historical metric in this report. Live shadow records are not a labeled test set: their event metrics use only reviewed incidents, while observation-level precision/recall/FPR/FNR/PR-AUC remain unknown without exhaustive pointwise ground truth. A CPU metric with matching percent units does not establish that the NAB-trained CPU artifact is calibrated to a new host. Non-CPU shadow signals use independent experimental per-metric rules; their scores are not comparable to the historical model table above. Keep all shadow outputs advisory. See [SHADOW_MODE.md](SHADOW_MODE.md) and [INCIDENT_EVALUATION.md](INCIDENT_EVALUATION.md).
