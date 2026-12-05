"""Causal CPU time-series features: every value at t uses only values <= t."""

from collections.abc import Sequence

import numpy as np
import pandas as pd

WINDOWS = (5, 20, 60)
BASIC_FEATURES = ["cpu_current", "cpu_lag_1", "cpu_lag_3", "cpu_lag_5", "cpu_lag_10"]
STATISTICAL_FEATURES = [
    f"cpu_{stat}_{window}"
    for window in WINDOWS
    for stat in ("mean", "std", "min", "max", "median", "range", "zscore")
]
TREND_FEATURES = [
    "cpu_change_1",
    "cpu_abs_change_1",
    "cpu_rate_change_1",
    "cpu_short_trend",
    "cpu_long_trend",
    "cpu_ema_20",
    "cpu_deviation_from_mean_20",
    "cpu_deviation_from_baseline",
    "cpu_robust_zscore_20",
    "cpu_consecutive_increases",
    "cpu_consecutive_decreases",
    "cpu_spike_indicator",
    "cpu_persistent_high_indicator",
]
FEATURE_GROUPS = {
    "basic": BASIC_FEATURES,
    "statistical": STATISTICAL_FEATURES,
    "trend": TREND_FEATURES,
    "robust": ["cpu_robust_zscore_20"],
    "basic_statistical": BASIC_FEATURES + STATISTICAL_FEATURES,
    "all": BASIC_FEATURES + STATISTICAL_FEATURES + TREND_FEATURES,
}


def _consecutive_sign_count(changes: pd.Series, sign: int, limit: int = 10) -> pd.Series:
    matching = changes.gt(0) if sign > 0 else changes.lt(0)
    groups = (~matching).cumsum()
    return matching.groupby(groups).cumcount().add(1).where(matching, 0).clip(upper=limit).astype(float)


def engineer_cpu_features(values: pd.Series | Sequence[float]) -> pd.DataFrame:
    """Return causal features indexed like the input; warm-up rows remain NaN."""
    cpu = pd.Series(values, dtype="float64").reset_index(drop=True)
    if cpu.empty:
        raise ValueError("CPU series must not be empty")
    if not np.isfinite(cpu.to_numpy()).all() or not cpu.between(0, 100).all():
        raise ValueError("CPU observations must be finite values between 0 and 100")

    features = pd.DataFrame(index=cpu.index)
    features["cpu_current"] = cpu
    for lag in (1, 3, 5, 10):
        features[f"cpu_lag_{lag}"] = cpu.shift(lag)

    past = cpu.shift(1)
    for window in WINDOWS:
        rolling = past.rolling(window=window, min_periods=window)
        mean = rolling.mean()
        std = rolling.std(ddof=0).replace(0, np.nan)
        features[f"cpu_mean_{window}"] = mean
        features[f"cpu_std_{window}"] = std
        features[f"cpu_min_{window}"] = rolling.min()
        features[f"cpu_max_{window}"] = rolling.max()
        features[f"cpu_median_{window}"] = rolling.median()
        features[f"cpu_range_{window}"] = features[f"cpu_max_{window}"] - features[f"cpu_min_{window}"]
        features[f"cpu_zscore_{window}"] = (cpu - mean) / std

    lag_one = cpu.shift(1)
    delta = cpu - lag_one
    features["cpu_change_1"] = delta
    features["cpu_abs_change_1"] = delta.abs()
    features["cpu_rate_change_1"] = delta / lag_one.replace(0, np.nan)
    features["cpu_short_trend"] = (cpu - cpu.shift(5)) / 5
    features["cpu_long_trend"] = (cpu - cpu.shift(20)) / 20
    features["cpu_ema_20"] = cpu.shift(1).ewm(span=20, adjust=False, min_periods=20).mean()
    features["cpu_deviation_from_mean_20"] = cpu - features["cpu_mean_20"]
    baseline = past.expanding(min_periods=20)
    baseline_mean = baseline.mean()
    baseline_std = baseline.std(ddof=0).replace(0, np.nan)
    features["cpu_deviation_from_baseline"] = (cpu - baseline_mean) / baseline_std
    median_20 = past.rolling(window=20, min_periods=20).median()
    mad_20 = past.rolling(window=20, min_periods=20).apply(
        lambda window: float(np.median(np.abs(window - np.median(window)))),
        raw=True,
    )
    features["cpu_robust_zscore_20"] = 0.6745 * (cpu - median_20) / mad_20.replace(0, np.nan)

    features["cpu_consecutive_increases"] = _consecutive_sign_count(delta, 1)
    features["cpu_consecutive_decreases"] = _consecutive_sign_count(delta, -1)
    mean_20 = features["cpu_mean_20"]
    std_20 = features["cpu_std_20"]
    features["cpu_spike_indicator"] = (cpu > mean_20 + 3 * std_20).astype(float).where(std_20.notna())
    high = (cpu > mean_20 + 2 * std_20).astype(float).where(std_20.notna())
    features["cpu_persistent_high_indicator"] = (high.rolling(3, min_periods=3).sum() >= 2).astype(float).where(high.rolling(3, min_periods=3).count() == 3)
    return features.replace([np.inf, -np.inf], np.nan)


def select_feature_group(features: pd.DataFrame, group: str) -> pd.DataFrame:
    if group not in FEATURE_GROUPS:
        raise ValueError(f"Unknown feature group: {group}")
    return features[FEATURE_GROUPS[group]]
