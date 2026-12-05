"""Chronological anomaly detection comparison on untouched future test data."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .paths import PROCESSED_ROOT

RESULTS_ROOT = Path(__file__).resolve().parents[2] / "results"
DEFAULT_DATASET = PROCESSED_ROOT / "nab" / "nab_aws_ec2_network_in_5abac7.csv"


def _episode_detection_delay(
    timestamps: pd.Series,
    actual: np.ndarray,
    predicted: np.ndarray,
) -> dict[str, Any]:
    indices = np.flatnonzero(actual)
    episodes: list[np.ndarray] = []
    if len(indices):
        groups = np.split(indices, np.where(np.diff(indices) != 1)[0] + 1)
        episodes = [group for group in groups if len(group)]
    delays: list[float] = []
    detected = 0
    ts = pd.to_datetime(timestamps)
    for episode in episodes:
        hits = episode[predicted[episode] == 1]
        if len(hits):
            detected += 1
            delays.append(max(0.0, float((ts.iloc[int(hits[0])] - ts.iloc[int(episode[0])]).total_seconds())))
    return {
        "episodes": len(episodes),
        "episodes_detected": detected,
        "mean_detection_delay_seconds": float(np.mean(delays)) if delays else None,
    }


def _compute_metrics(
    timestamps: pd.Series,
    actual: np.ndarray,
    predicted: np.ndarray,
) -> dict[str, Any]:
    tn, fp, fn, tp = (int(v) for v in confusion_matrix(actual, predicted, labels=[0, 1]).ravel())
    delay = _episode_detection_delay(timestamps, actual, predicted)
    return {
        "rows": int(len(actual)),
        "normal_rows": int((actual == 0).sum()),
        "anomaly_rows": int((actual == 1).sum()),
        "precision": float(precision_score(actual, predicted, zero_division=0)),
        "recall": float(recall_score(actual, predicted, zero_division=0)) if actual.sum() else None,
        "f1_score": float(f1_score(actual, predicted, zero_division=0)) if actual.sum() else None,
        "false_positive_rate": float(fp / (fp + tn)) if (fp + tn) else None,
        "false_negative_rate": float(fn / (fn + tp)) if (fn + tp) else None,
        "detection_delay_seconds": delay["mean_detection_delay_seconds"],
        "episodes": delay["episodes"],
        "episodes_detected": delay["episodes_detected"],
        "confusion_matrix": {
            "true_negative": tn,
            "false_positive": fp,
            "false_negative": fn,
            "true_positive": tp,
        },
    }


def _adaptive_robust_ewma_scores(
    values: pd.Series,
    window: int = 20,
    alpha: float = 0.2,
) -> np.ndarray:
    """Causal rolling median/MAD + EWMA residual score using only past observations."""
    past = values.shift(1)
    median = past.rolling(window=window, min_periods=window).median()
    mad = past.rolling(window=window, min_periods=window).apply(
        lambda w: float(np.median(np.abs(w - np.median(w)))),
        raw=True,
    )
    ewma = past.ewm(alpha=alpha, adjust=False, min_periods=window).mean()
    center = 0.5 * median + 0.5 * ewma
    scale = (1.4826 * mad).replace(0, np.nan)
    fallback_std = past.rolling(window=window, min_periods=window).std(ddof=0).replace(0, np.nan)
    scale = scale.fillna(fallback_std).fillna(1e-6)
    return ((values - center).abs() / scale).fillna(0.0).to_numpy(dtype=float)


def _rolling_mean_std_scores(values: pd.Series, window: int = 60) -> np.ndarray:
    past = values.shift(1)
    mean = past.rolling(window=window, min_periods=window).mean()
    std = past.rolling(window=window, min_periods=window).std(ddof=0).replace(0, np.nan).fillna(1e-6)
    return ((values - mean).abs() / std).fillna(0.0).to_numpy(dtype=float)


def _select_validation_threshold(scores: np.ndarray, labels: np.ndarray) -> tuple[float, str]:
    if int(labels.sum()) == 0:
        return float(np.quantile(scores, 0.99, method="higher")), "validation_p99_no_positives"
    candidates = np.unique(np.quantile(scores, np.linspace(0.50, 0.995, 50)))
    best_key: tuple[float, float, float] | None = None
    best_threshold = float(candidates[-1])
    for threshold in candidates:
        pred = (scores >= threshold).astype(np.int8)
        f1 = float(f1_score(labels, pred, zero_division=0))
        prec = float(precision_score(labels, pred, zero_division=0))
        key = (f1, prec, float(threshold))
        if best_key is None or key > best_key:
            best_key = key
            best_threshold = float(threshold)
    return best_threshold, "validation_max_f1"


def run_adaptive_comparison(
    dataset_path: Path = DEFAULT_DATASET,
    output_path: Path | None = None,
) -> dict[str, Any]:
    if not dataset_path.is_file():
        raise FileNotFoundError(f"Dataset not found: {dataset_path}")
    frame = pd.read_csv(dataset_path)
    if not {"timestamp", "value", "is_anomaly"}.issubset(frame.columns):
        raise ValueError("Dataset must include timestamp, value, and is_anomaly columns")
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    frame["is_anomaly"] = pd.to_numeric(frame["is_anomaly"], errors="coerce").astype(np.int8)
    if (
        frame["timestamp"].isna().any()
        or not frame["timestamp"].is_monotonic_increasing
        or not np.isfinite(frame["value"].to_numpy()).all()
    ):
        raise ValueError("Dataset timestamps and values must be valid, finite, and chronological")
    frame = frame.drop_duplicates(subset=["timestamp"], keep="first").reset_index(drop=True)

    n = len(frame)
    train_end = int(n * 0.50)
    val_end = int(n * 0.70)
    train = frame.iloc[:train_end].copy()
    val = frame.iloc[train_end:val_end].copy()
    test = frame.iloc[val_end:].copy()

    leakage_ok = bool(
        train["timestamp"].max() < val["timestamp"].min()
        and val["timestamp"].max() < test["timestamp"].min()
    )
    if not leakage_ok:
        raise ValueError("Chronological split leakage detected")

    # Causal feature scores over the full series (each row t only uses < t)
    existing_scores = _rolling_mean_std_scores(frame["value"], window=60)
    adaptive_scores = _adaptive_robust_ewma_scores(frame["value"], window=20, alpha=0.2)

    # Isolation Forest trained strictly on normal rows in train
    normal_train = train.loc[train["is_anomaly"] == 0, ["value"]]
    if len(normal_train) < 30:
        raise ValueError("Insufficient normal training rows for IsolationForest")
    iso_forest = Pipeline(
        [
            ("scaler", StandardScaler()),
            ("model", IsolationForest(n_estimators=100, contamination=0.05, random_state=17)),
        ]
    )
    iso_forest.fit(normal_train)
    iso_val_scores = -iso_forest.decision_function(val[["value"]])
    iso_test_scores = -iso_forest.decision_function(test[["value"]])

    val_labels = val["is_anomaly"].to_numpy(dtype=np.int8)
    test_labels = test["is_anomaly"].to_numpy(dtype=np.int8)

    existing_threshold = 3.0
    adaptive_threshold, adaptive_policy = _select_validation_threshold(
        adaptive_scores[train_end:val_end], val_labels
    )
    iso_threshold = 0.0  # native decision_function < 0

    models = {
        "existing_statistical_detector": {
            "description": "Causal 60-sample rolling mean/std z-score >= 3.0",
            "threshold": existing_threshold,
            "threshold_policy": "fixed_3sigma",
            "validation": _compute_metrics(
                val["timestamp"], val_labels, (existing_scores[train_end:val_end] >= existing_threshold).astype(np.int8)
            ),
            "test": _compute_metrics(
                test["timestamp"], test_labels, (existing_scores[val_end:] >= existing_threshold).astype(np.int8)
            ),
        },
        "isolation_forest": {
            "description": "StandardScaler + IsolationForest(n_estimators=100, contamination=0.05) fit on normal train",
            "threshold": iso_threshold,
            "threshold_policy": "native_decision_boundary",
            "validation": _compute_metrics(
                val["timestamp"], val_labels, (iso_val_scores > iso_threshold).astype(np.int8)
            ),
            "test": _compute_metrics(
                test["timestamp"], test_labels, (iso_test_scores > iso_threshold).astype(np.int8)
            ),
        },
        "adaptive_thresholds_median_mad_ewma": {
            "description": "Causal 20-sample rolling median/MAD + EWMA (alpha=0.2) with validation-calibrated threshold",
            "threshold": adaptive_threshold,
            "threshold_policy": adaptive_policy,
            "validation": _compute_metrics(
                val["timestamp"], val_labels, (adaptive_scores[train_end:val_end] >= adaptive_threshold).astype(np.int8)
            ),
            "test": _compute_metrics(
                test["timestamp"], test_labels, (adaptive_scores[val_end:] >= adaptive_threshold).astype(np.int8)
            ),
        },
    }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "evaluation_type": "chronological_untouched_future_test",
        "dataset": dataset_path.name,
        "splits": {
            "train_rows": int(len(train)),
            "train_anomalies": int(train["is_anomaly"].sum()),
            "validation_rows": int(len(val)),
            "validation_anomalies": int(val["is_anomaly"].sum()),
            "test_rows": int(len(test)),
            "test_anomalies": int(test["is_anomaly"].sum()),
        },
        "leakage_checks": {
            "strict_chronological_order": leakage_ok,
            "causal_features_only": True,
            "test_labels_excluded_from_fit_and_threshold": True,
        },
        "models": models,
        "advisory_only": True,
    }
    destination = output_path or (RESULTS_ROOT / "adaptive_model_comparison.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    print(json.dumps(run_adaptive_comparison(), indent=2))
