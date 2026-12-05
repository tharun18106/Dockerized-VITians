"""Evaluate the trained model on the later, independently labeled time range."""

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

from .paths import MODEL_PATH, PROCESSED_ROOT, REPORTS_ROOT


def _episode_latencies(frame: pd.DataFrame, actual: np.ndarray, predicted: np.ndarray) -> dict[str, Any]:
    indices = np.flatnonzero(actual)
    episodes: list[np.ndarray] = []
    if len(indices):
        groups = np.split(indices, np.where(np.diff(indices) != 1)[0] + 1)
        episodes = [group for group in groups if len(group)]
    latencies: list[float] = []
    detected = 0
    timestamps = pd.to_datetime(frame["timestamp"])
    for episode in episodes:
        hits = episode[predicted[episode]]
        if len(hits):
            detected += 1
            latencies.append(max(0.0, (timestamps.iloc[int(hits[0])] - timestamps.iloc[int(episode[0])]).total_seconds()))
    return {
        "anomaly_episodes": len(episodes),
        "episodes_detected": detected,
        "episodes_missed": len(episodes) - detected,
        "mean_detection_latency_seconds": float(np.mean(latencies)) if latencies else None,
    }


def evaluate_model(
    model_path: Path = MODEL_PATH,
    evaluation_path: Path = PROCESSED_ROOT / "nab" / "cpu_evaluation.csv",
    reports_path: Path = REPORTS_ROOT,
    training_path: Path = PROCESSED_ROOT / "nab" / "cpu_train.csv",
) -> dict[str, Any]:
    if not model_path.is_file() or not evaluation_path.is_file() or not training_path.is_file():
        raise FileNotFoundError("The trained model and processed CPU train/evaluation CSVs are required")
    training = pd.read_csv(training_path)
    evaluation = pd.read_csv(evaluation_path)
    required = {"timestamp", "cpu_percent", "is_anomaly"}
    if not required.issubset(evaluation.columns):
        raise ValueError(f"Evaluation CSV must contain {sorted(required)}")
    timestamps = pd.to_datetime(evaluation["timestamp"], errors="coerce")
    values = pd.to_numeric(evaluation["cpu_percent"], errors="coerce")
    labels = pd.to_numeric(evaluation["is_anomaly"], errors="coerce")
    if timestamps.isna().any() or timestamps.duplicated().any() or not timestamps.is_monotonic_increasing:
        raise ValueError("Evaluation timestamps must be valid, unique, and chronological")
    if "timestamp" not in training:
        raise ValueError("Training CSV must include timestamps to verify chronological separation")
    training_timestamps = pd.to_datetime(training["timestamp"], errors="coerce")
    if (
        training_timestamps.isna().any()
        or training_timestamps.duplicated().any()
        or training_timestamps.max() >= timestamps.min()
    ):
        raise ValueError("Training and evaluation timestamps overlap or are not strictly chronological")
    if values.isna().any() or not np.isfinite(values.to_numpy()).all():
        raise ValueError("Evaluation features must be finite numeric values")
    if labels.isna().any() or not labels.isin([0, 1]).all():
        raise ValueError("Evaluation labels must be binary")

    model = joblib.load(model_path)
    actual = labels.to_numpy(dtype=np.int8)
    predicted = model.predict(evaluation[["cpu_percent"]]).astype(np.int8)
    predicted = (predicted == -1).astype(np.int8)
    matrix = confusion_matrix(actual, predicted, labels=[0, 1])
    tn, fp, fn, tp = (int(value) for value in matrix.ravel())
    report: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "evaluation_type": "public_real_dataset",
        "dataset": "NAB realAWSCloudwatch/ec2_cpu_utilization_5f5533.csv",
        "model_name": "IsolationForest",
        "feature_names": ["cpu_percent"],
        "evaluation_rows": int(len(evaluation)),
        "normal_observations": int((actual == 0).sum()),
        "anomalous_observations": int((actual == 1).sum()),
        "accuracy": float(accuracy_score(actual, predicted)),
        "precision": float(precision_score(actual, predicted, zero_division=0)),
        "recall": float(recall_score(actual, predicted, zero_division=0)),
        "f1_score": float(f1_score(actual, predicted, zero_division=0)),
        "false_positive_rate": float(fp / (fp + tn)) if fp + tn else None,
        "confusion_matrix": {"true_negative": tn, "false_positive": fp, "false_negative": fn, "true_positive": tp},
        "detection_latency": _episode_latencies(evaluation, actual, predicted),
        "split_method": "chronological; earliest 70% used for training, later 30% held out for evaluation",
        "detection_latency_definition": "Time from the first labeled anomalous observation to the first prediction within each contiguous labeled window; does not include service polling or response time.",
        "warnings": [
            "This is a point-wise evaluation on one univariate AWS CPU series, not a multi-service production benchmark.",
            "NAB labels mark anomaly windows; they do not supply incident root causes.",
            "The Isolation Forest contamination setting is an assumption and the score is not a calibrated probability.",
        ],
    }
    reports_path.mkdir(parents=True, exist_ok=True)
    (reports_path / "evaluation_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (reports_path / "classification_report.txt").write_text(
        classification_report(actual, predicted, labels=[0, 1], target_names=["normal", "anomaly"], zero_division=0),
        encoding="utf-8",
    )

    figure, axis = plt.subplots(figsize=(5, 4))
    image = axis.imshow(matrix, interpolation="nearest", cmap="Blues")
    figure.colorbar(image, ax=axis)
    axis.set(
        xticks=[0, 1],
        yticks=[0, 1],
        xticklabels=["normal", "anomaly"],
        yticklabels=["normal", "anomaly"],
        xlabel="Predicted label",
        ylabel="True label",
        title="NAB AWS CPU Isolation Forest",
    )
    for row in range(2):
        for column in range(2):
            axis.text(column, row, str(matrix[row, column]), ha="center", va="center")
    figure.tight_layout()
    figure.savefig(reports_path / "confusion_matrix.png", dpi=150)
    plt.close(figure)

    comparison_path = reports_path / "model_comparison.csv"
    with comparison_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=["model", "status", "reason", "precision", "recall", "f1_score", "false_positive_rate"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "model": "IsolationForest",
                "status": "evaluated",
                "reason": "Unsupervised; trained on normal-only chronological training segment",
                "precision": report["precision"],
                "recall": report["recall"],
                "f1_score": report["f1_score"],
                "false_positive_rate": report["false_positive_rate"],
            }
        )
        reason = "Not trained: one annotated univariate series does not support a leakage-safe machine-wise or independent-entity supervised split."
        for name in ("RandomForest", "LogisticRegression", "XGBoost"):
            writer.writerow(
                {
                    "model": name,
                    "status": "not_run",
                    "reason": reason if name != "XGBoost" else f"{reason} XGBoost is also not a project dependency.",
                }
            )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    parser.add_argument("--evaluation-csv", type=Path, default=PROCESSED_ROOT / "nab" / "cpu_evaluation.csv")
    parser.add_argument("--training-csv", type=Path, default=PROCESSED_ROOT / "nab" / "cpu_train.csv")
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_ROOT)
    args = parser.parse_args()
    print(json.dumps(evaluate_model(args.model, args.evaluation_csv, args.reports_dir, args.training_csv), indent=2))


if __name__ == "__main__":
    main()
