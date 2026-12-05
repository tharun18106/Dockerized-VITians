# Causal CPU Feature Engineering

`backend/ml/features.py::engineer_cpu_features` accepts one ordered CPU series and returns an aligned frame. All lag and rolling context is derived from the current/past observations; rolling baselines are shifted to exclude the current value where a historical reference is intended. No future measurements or anomaly labels are used.

| Feature family | Generated features |
| --- | --- |
| Current and lagged values | `cpu_current`, lags 1, 3, 5, and 10 |
| Trailing statistics | Mean, population standard deviation, min, max, median, range, and current-vs-past z-score over 5, 20, and 60 observations |
| Trend and smoothing | One-step difference, absolute difference, relative change, 5/20-step slopes, previous-observation EMA(20), and deviation from the trailing mean |
| Long baseline | Expanding past-only standardized deviation with a 20-observation minimum |
| Robust context | Absolute rolling median/MAD z-score over 20 past observations |
| Pattern context | Consecutive increase/decrease count, >3-standard-deviation spike flag, and >=2-of-3 elevated observation flag |

The first 60 rows are warm-up NaNs for features requiring that full history and are not scored. Nonfinite CPU input and values outside 0–100 are rejected. At a live data boundary, history must be populated only from legitimately earlier observations; the NAB challenger artifact has not been installed in the live API because its evaluation is inadequate.

Feature groups (`basic`, `statistical`, `trend`, `basic_statistical`, `all`, and `robust`) support comparisons without joining incompatible source series. RandomForest impurity importance is descriptive training-only information, not causal explanation.
