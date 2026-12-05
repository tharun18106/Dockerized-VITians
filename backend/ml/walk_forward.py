"""Leakage-aware walk-forward comparison for the NAB AWS CPU series."""

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .advanced_pipeline import _stateful_predictions
from .dataset_utils import anomaly_windows, apply_labels
from .features import engineer_cpu_features
from .paths import DATA_ROOT, MODELS_ROOT, NAB_DATASETS
from .train import DEFAULT_CONTAMINATION, RANDOM_STATE

RESULTS_ROOT = Path("results")
ASSESSMENT_START_FRACTION = 0.40
FOLD_WIDTH_FRACTION = 0.10
UPPER_SCORE_QUANTILE = 0.99
LOWER_SCORE_QUANTILE = 0.90
STATISTICAL_WINDOW = 60


def _metrics(labels: np.ndarray, predicted: np.ndarray, scores: np.ndarray | None = None) -> dict[str, Any]:
    labels = np.asarray(labels, dtype=np.int8)
    predicted = np.asarray(predicted, dtype=np.int8)
    tn, fp, fn, tp = (int(value) for value in confusion_matrix(labels, predicted, labels=[0, 1]).ravel())
    positive_count = int(labels.sum())
    result: dict[str, Any] = {
        "rows": int(len(labels)),
        "normal": int((labels == 0).sum()),
        "anomaly": positive_count,
        "anomaly_prevalence": float(positive_count / len(labels)) if len(labels) else None,
        "accuracy": float(accuracy_score(labels, predicted)) if len(labels) else None,
        "precision": float(precision_score(labels, predicted, zero_division=0)) if len(labels) else None,
        "recall": float(recall_score(labels, predicted, zero_division=0)) if positive_count else None,
        "f1_score": float(f1_score(labels, predicted, zero_division=0)) if positive_count else None,
        "false_positive_rate": float(fp / (fp + tn)) if fp + tn else None,
        "false_negative_rate": float(fn / (fn + tp)) if fn + tp else None,
        "confusion_matrix": {
            "true_negative": tn,
            "false_positive": fp,
            "false_negative": fn,
            "true_positive": tp,
        },
        "average_precision": None,
    }
    if positive_count and positive_count < len(labels) and scores is not None:
        result["average_precision"] = float(average_precision_score(labels, scores))
    return result


def _walk_forward_boundaries(row_count: int) -> list[dict[str, tuple[int, int]]]:
    """Create six disjoint 10% assessment blocks with only prior data for fit/calibration."""
    if row_count < 100:
        raise ValueError("At least 100 chronologically ordered rows are required")
    boundaries: list[dict[str, tuple[int, int]]] = []
    for fold_number in range(int(ASSESSMENT_START_FRACTION / FOLD_WIDTH_FRACTION), 10):
        test_start = int(row_count * fold_number * FOLD_WIDTH_FRACTION)
        test_end = row_count if fold_number == 9 else int(row_count * (fold_number + 1) * FOLD_WIDTH_FRACTION)
        validation_start = int(row_count * (fold_number - 1) * FOLD_WIDTH_FRACTION)
        boundaries.append(
            {
                "training": (0, validation_start),
                "validation": (validation_start, test_start),
                "assessment": (test_start, test_end),
            }
        )
    return boundaries


def _fit_isolation_forest(values: np.ndarray) -> Pipeline:
    estimator = Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "isolation_forest",
                IsolationForest(
                    n_estimators=300,
                    contamination=DEFAULT_CONTAMINATION,
                    random_state=RANDOM_STATE,
                    n_jobs=-1,
                ),
            ),
        ]
    )
    estimator.fit(pd.DataFrame({"cpu_percent": values}))
    return estimator


def _threshold_for_validation(
    scores: np.ndarray,
    labels: np.ndarray,
    cpu_values: np.ndarray,
) -> tuple[float, float, str, dict[str, Any]]:
    if not len(scores) or not np.isfinite(scores).all():
        raise ValueError("Validation scores must be nonempty and finite")
    lower = float(np.quantile(scores, LOWER_SCORE_QUANTILE, method="higher"))
    if int(np.sum(labels)) == 0:
        upper = float(np.quantile(scores, UPPER_SCORE_QUANTILE, method="higher"))
        predictions, _ = _stateful_predictions(scores, upper, lower, cpu_values=cpu_values)
        return upper, lower, "99th percentile of validation scores (no validation positives)", _metrics(labels, predictions)

    best: tuple[float, float, float] | None = None
    best_predictions: np.ndarray | None = None
    for threshold in np.unique(scores):
        predictions, _ = _stateful_predictions(scores, float(threshold), lower, cpu_values=cpu_values)
        metrics = _metrics(labels, predictions)
        candidate = (metrics["f1_score"] or 0.0, metrics["precision"] or 0.0, float(threshold))
        if best is None or candidate > best:
            best = candidate
            best_predictions = predictions
    if best is None or best_predictions is None:
        raise RuntimeError("Unable to select an operating threshold from validation data")
    return best[2], lower, "maximum validation F1; ties prefer precision then higher threshold", _metrics(labels, best_predictions)


def _psi(reference: np.ndarray, current: np.ndarray) -> float | None:
    quantiles = np.unique(np.quantile(reference, np.linspace(0, 1, 11)))
    if len(quantiles) < 2:
        return None
    edges = np.r_[-np.inf, quantiles[1:-1], np.inf]
    reference_counts = np.histogram(reference, bins=edges)[0].astype(float)
    current_counts = np.histogram(current, bins=edges)[0].astype(float)
    reference_share = np.maximum(reference_counts / reference_counts.sum(), 1e-6)
    current_share = np.maximum(current_counts / current_counts.sum(), 1e-6)
    return float(np.sum((current_share - reference_share) * np.log(current_share / reference_share)))


def _distribution(frame: pd.DataFrame, start: int, end: int) -> dict[str, Any]:
    section = frame.iloc[start:end]
    values = section.cpu_percent
    return {
        "start": section.timestamp.iloc[0].isoformat(),
        "end": section.timestamp.iloc[-1].isoformat(),
        "rows": int(len(section)),
        "anomaly_labels": int(section.is_anomaly.sum()),
        "anomaly_prevalence": float(section.is_anomaly.mean()),
        "cpu_mean": float(values.mean()),
        "cpu_std": float(values.std(ddof=0)),
        "cpu_median": float(values.median()),
        "cpu_p10": float(values.quantile(0.10)),
        "cpu_p90": float(values.quantile(0.90)),
    }


def reproduce_historical_results(
    data_root: Path = DATA_ROOT,
    model_root: Path = MODELS_ROOT,
    results_root: Path = RESULTS_ROOT,
) -> dict[str, Any]:
    """Recalculate the already-published baseline and challenger results without writing over them."""
    source_path = data_root / "raw" / "nab" / str(NAB_DATASETS[0]["relative_path"])
    labels_path = data_root / "raw" / "nab" / "labels" / "combined_windows.json"
    baseline_path = model_root / "nab_cpu_isolation_forest.joblib"
    baseline_metadata_path = model_root / "nab_cpu_isolation_forest.json"
    challenger_path = model_root / "challenger" / "cpu_challenger.joblib"
    challenger_metadata_path = model_root / "challenger" / "cpu_challenger.json"
    historical_report_path = results_root / "baseline_reproduction" / "evaluation_report.json"
    historical_challenger_path = results_root / "final_evaluation.json"
    required = (
        source_path,
        labels_path,
        baseline_path,
        baseline_metadata_path,
        challenger_path,
        challenger_metadata_path,
        historical_report_path,
        historical_challenger_path,
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"Required source, model, or report files are missing: {missing}")

    frame = pd.read_csv(source_path, parse_dates=["timestamp"]).rename(columns={"value": "cpu_percent"})
    frame["is_anomaly"] = apply_labels(
        frame.timestamp,
        anomaly_windows(labels_path, str(NAB_DATASETS[0]["relative_path"])),
    ).astype(np.int8)
    evaluation_start = int(len(frame) * 0.70)
    evaluation = frame.iloc[evaluation_start:]
    labels = evaluation.is_anomaly.to_numpy(dtype=np.int8)

    baseline_model = joblib.load(baseline_path)
    baseline_prediction = (baseline_model.predict(evaluation[["cpu_percent"]]) == -1).astype(np.int8)
    baseline_scores = -baseline_model.decision_function(evaluation[["cpu_percent"]])
    baseline_metrics = _metrics(labels, baseline_prediction, baseline_scores)

    challenger_model = joblib.load(challenger_path)
    challenger_metadata = json.loads(challenger_metadata_path.read_text(encoding="utf-8"))
    if not isinstance(challenger_model, dict) or challenger_model.get("kind") != "rolling_median_mad":
        raise ValueError("The recorded challenger artifact is not the expected rolling median/MAD recipe")
    challenger_features = engineer_cpu_features(frame.cpu_percent)
    challenger_scores = challenger_features["cpu_robust_zscore_20"].abs().iloc[evaluation_start:].to_numpy()
    challenger_prediction, _ = _stateful_predictions(
        challenger_scores,
        float(challenger_metadata["selected_threshold"]),
        float(challenger_metadata["lower_hysteresis_threshold"]),
    )
    challenger_metrics = _metrics(labels, challenger_prediction, challenger_scores)

    expected_baseline = json.loads(historical_report_path.read_text(encoding="utf-8"))
    expected_challenger = json.loads(historical_challenger_path.read_text(encoding="utf-8"))["metrics"]
    for name, actual, expected in (
        ("baseline", baseline_metrics, expected_baseline),
        ("challenger", challenger_metrics, expected_challenger),
    ):
        for metric in ("precision", "recall", "f1_score", "false_positive_rate"):
            if not np.isclose(actual[metric], expected[metric], atol=1e-12):
                raise AssertionError(f"Reproduced {name} {metric} differs from its existing report")
        if actual["confusion_matrix"] != expected["confusion_matrix"]:
            raise AssertionError(f"Reproduced {name} confusion matrix differs from its existing report")

    return {
        "source_period": {
            "start": evaluation.timestamp.iloc[0].isoformat(),
            "end": evaluation.timestamp.iloc[-1].isoformat(),
            "rows": int(len(evaluation)),
            "anomaly_labels": int(labels.sum()),
        },
        "baseline_model_sha256": hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        "baseline": baseline_metrics,
        "challenger_model_id": challenger_metadata["model_id"],
        "challenger": challenger_metrics,
        "matches_existing_reports": True,
        "fresh_independent_test": False,
        "limitation": "This period and its anomaly episode were already evaluated and are reproduced only for traceability, not treated as an independent test.",
    }


def run_walk_forward(
    data_root: Path = DATA_ROOT,
    model_root: Path = MODELS_ROOT,
    results_root: Path = RESULTS_ROOT,
    output_path: Path | None = None,
) -> dict[str, Any]:
    source_path = data_root / "raw" / "nab" / str(NAB_DATASETS[0]["relative_path"])
    labels_path = data_root / "raw" / "nab" / "labels" / "combined_windows.json"
    frame = pd.read_csv(source_path, parse_dates=["timestamp"]).rename(columns={"value": "cpu_percent"})
    frame["is_anomaly"] = apply_labels(
        frame.timestamp,
        anomaly_windows(labels_path, str(NAB_DATASETS[0]["relative_path"])),
    ).astype(np.int8)
    if (
        frame.timestamp.isna().any()
        or frame.timestamp.duplicated().any()
        or not frame.timestamp.is_monotonic_increasing
        or not np.isfinite(frame.cpu_percent.to_numpy()).all()
    ):
        raise ValueError("The source series must have finite values and unique chronological timestamps")

    features = engineer_cpu_features(frame.cpu_percent)
    past = frame.cpu_percent.shift(1)
    statistical_mean = past.rolling(STATISTICAL_WINDOW, min_periods=STATISTICAL_WINDOW).mean()
    statistical_std = past.rolling(STATISTICAL_WINDOW, min_periods=STATISTICAL_WINDOW).std(ddof=0).replace(0, np.nan)
    features["statistical_score"] = ((frame.cpu_percent - statistical_mean) / statistical_std).abs()

    model_results: dict[str, dict[str, Any]] = {
        name: {"folds": [], "labels": [], "predictions": [], "normalized_scores": []}
        for name in ("IsolationForest", "RobustMedianMAD", "RollingMeanStd")
    }
    folds: list[dict[str, Any]] = []
    for fold_number, boundaries in enumerate(_walk_forward_boundaries(len(frame)), start=1):
        train_start, train_end = boundaries["training"]
        validation_start, validation_end = boundaries["validation"]
        assessment_start, assessment_end = boundaries["assessment"]
        train = frame.iloc[train_start:train_end]
        validation = frame.iloc[validation_start:validation_end]
        assessment = frame.iloc[assessment_start:assessment_end]
        normal_training = train.loc[train.is_anomaly == 0, "cpu_percent"].to_numpy(dtype=float)
        if len(normal_training) < 100:
            raise ValueError(f"Fold {fold_number} has fewer than 100 normal training observations")
        forest = _fit_isolation_forest(normal_training)
        fold_record: dict[str, Any] = {
            "fold": fold_number,
            "training_period": {
                "start": train.timestamp.iloc[0].isoformat(),
                "end": train.timestamp.iloc[-1].isoformat(),
                "rows": int(len(train)),
                "normal_fit_rows": int(len(normal_training)),
                "anomaly_labels_excluded_from_fit": int(train.is_anomaly.sum()),
            },
            "validation_period": {
                "start": validation.timestamp.iloc[0].isoformat(),
                "end": validation.timestamp.iloc[-1].isoformat(),
                "rows": int(len(validation)),
                "anomalies": int(validation.is_anomaly.sum()),
            },
            "assessment_period": {
                "start": assessment.timestamp.iloc[0].isoformat(),
                "end": assessment.timestamp.iloc[-1].isoformat(),
                "rows": int(len(assessment)),
                "anomalies": int(assessment.is_anomaly.sum()),
            },
            "models": {},
        }
        for name in model_results:
            if name == "IsolationForest":
                validation_scores = -forest.decision_function(validation[["cpu_percent"]])
                assessment_scores = -forest.decision_function(assessment[["cpu_percent"]])
            elif name == "RobustMedianMAD":
                score_series = features["cpu_robust_zscore_20"].abs()
                validation_scores = score_series.iloc[validation_start:validation_end].to_numpy()
                assessment_scores = score_series.iloc[assessment_start:assessment_end].to_numpy()
            else:
                score_series = features["statistical_score"]
                validation_scores = score_series.iloc[validation_start:validation_end].to_numpy()
                assessment_scores = score_series.iloc[assessment_start:assessment_end].to_numpy()

            if not np.isfinite(validation_scores).all() or not np.isfinite(assessment_scores).all():
                raise ValueError(f"{name} produced invalid scores in fold {fold_number}")
            validation_labels = validation.is_anomaly.to_numpy(dtype=np.int8)
            assessment_labels = assessment.is_anomaly.to_numpy(dtype=np.int8)
            upper, lower, selection_method, validation_metrics = _threshold_for_validation(
                validation_scores,
                validation_labels,
                validation.cpu_percent.to_numpy(),
            )
            predictions, _ = _stateful_predictions(
                assessment_scores,
                upper,
                lower,
                cpu_values=assessment.cpu_percent.to_numpy(),
            )
            assessment_metrics = _metrics(assessment_labels, predictions, assessment_scores)
            empirical_scores = np.searchsorted(
                np.sort(validation_scores),
                assessment_scores,
                side="right",
            ) / len(validation_scores)
            item = {
                "threshold": upper,
                "lower_hysteresis_threshold": lower,
                "threshold_selection": selection_method,
                "validation_metrics": validation_metrics,
                "assessment_metrics": assessment_metrics,
                "assessment_score_mean": float(np.mean(assessment_scores)),
                "assessment_score_p90": float(np.quantile(assessment_scores, 0.90)),
                "validation_exceedance_rate": float(np.mean(validation_scores >= upper)),
            }
            fold_record["models"][name] = item
            model_results[name]["folds"].append(item)
            model_results[name]["labels"].extend(assessment_labels.tolist())
            model_results[name]["predictions"].extend(predictions.tolist())
            model_results[name]["normalized_scores"].extend(empirical_scores.tolist())
        folds.append(fold_record)

    model_summary: dict[str, Any] = {}
    for name, values in model_results.items():
        labels = np.asarray(values["labels"], dtype=np.int8)
        predictions = np.asarray(values["predictions"], dtype=np.int8)
        normalized_scores = np.asarray(values["normalized_scores"], dtype=float)
        model_summary[name] = {
            "out_of_fold_metrics": _metrics(labels, predictions, normalized_scores),
            "assessment_folds": len(values["folds"]),
            "positive_assessment_folds": sum(
                fold["assessment_metrics"]["anomaly"] > 0
                for fold in values["folds"]
            ),
            "thresholds_selected_on": "validation window only; F1 when positive labels exist, otherwise nominal 99th percentile score",
            "fold_metrics": [
                {
                    "fold": fold_number,
                    "validation_period": folds[fold_number - 1]["validation_period"],
                    "assessment_period": folds[fold_number - 1]["assessment_period"],
                    **fold,
                }
                for fold_number, fold in enumerate(values["folds"], start=1)
            ],
        }

    reference_end = int(len(frame) * 0.30)
    period_drift: list[dict[str, Any]] = []
    for decile in range(10):
        start = int(len(frame) * decile / 10)
        end = len(frame) if decile == 9 else int(len(frame) * (decile + 1) / 10)
        record = _distribution(frame, start, end)
        record["period"] = f"{decile * 10}-{(decile + 1) * 10}%"
        record["cpu_psi_vs_first_30_percent"] = _psi(
            frame.cpu_percent.iloc[:reference_end].to_numpy(),
            frame.cpu_percent.iloc[start:end].to_numpy(),
        )
        period_drift.append(record)

    report = {
        "evaluation_type": "retrospective_walk_forward_validation",
        "dataset": "NAB v1.1 realAWSCloudwatch/ec2_cpu_utilization_5f5533.csv",
        "source_rows": int(len(frame)),
        "source_period": {
            "start": frame.timestamp.iloc[0].isoformat(),
            "end": frame.timestamp.iloc[-1].isoformat(),
        },
        "methodology": {
            "assessment_periods": "six sequential 10% blocks from 40% through 100%; all models use identical blocks",
            "fold_order": "expanding training prefix; immediately preceding 10% validation block; next 10% assessment block",
            "model_fit": "Isolation Forest is refit per fold using only prior normal-labeled CPU rows; anomaly-labeled training rows are excluded",
            "threshold_selection": "validation labels only: maximize stateful F1, ties prefer precision then higher threshold; if validation has no positives, use the validation-score 99th percentile. Lower hysteresis threshold is the validation-score 90th percentile.",
            "prediction_policy": "shared 2-of-3 activation and three-consecutive-below-lower-threshold resolution",
            "score_features": {
                "IsolationForest": "300-tree CPU-only Isolation Forest, contamination 0.02, random_state 17; higher negative decision_function means more anomalous",
                "RobustMedianMAD": "absolute causal rolling robust z-score with 20 previous observations",
                "RollingMeanStd": f"absolute causal rolling z-score with {STATISTICAL_WINDOW} previous observations",
            },
            "pr_auc": "Average precision computed from continuous assessment scores per fold; pooled out-of-fold scores are ranked against each fold's validation-score distribution before aggregation.",
            "selection_objective": "F1 with precision/high-threshold tie-breakers when validation has positives; false-alarm score quantile when it does not. Accuracy is reported descriptively and is never used for selection.",
            "class_imbalance": "Report anomaly prevalence and confusion counts per fold; PR-AUC is undefined in folds with no positive labels.",
        },
        "fresh_independent_future_test_available": False,
        "fresh_test_limitation": "The series ends on 2014-02-28 and both labeled episodes have already appeared in historical evaluation. Walk-forward assessment is retrospective and does not create an untouched future test.",
        "feature_leakage_review": {
            "result": "No temporal leakage identified in the causal feature formulas reviewed.",
            "evidence": "Rolling statistics and the expanding baseline use cpu.shift(1); lags and EMA use only current/past observations; current-row deltas/spikes use only the current metric and prior context. Model scalers/imputers are fitted only on each fold's prior training observations.",
            "caveat": "Labels are used to exclude known anomalies from Isolation Forest fitting and to select thresholds in prior validation blocks, never as input features or assessment-time inputs.",
        },
        "historical_reproduction": reproduce_historical_results(data_root, model_root, results_root),
        "models": model_summary,
        "folds": folds,
        "chronological_drift": {
            "reference_period": "first 30% of the series",
            "periods": period_drift,
            "interpretation": "PSI is descriptive; it does not establish a causal mechanism or model degradation by itself.",
        },
        "deployment_decision": {
            "advisory_only": True,
            "improved_model_demonstrated": False,
            "reason": "Only one anomaly episode occurs in the walk-forward assessment blocks, and it is not a fresh independent test. Repeated metrics on one univariate series cannot establish generalizable superiority or production readiness.",
            "required_next_evidence": [
                "New, representative, labeled future data from multiple independent services or entities.",
                "A pre-registered operating objective balancing missed incidents, false alerts, and alert burden.",
                "Independent temporal test evaluation with threshold frozen before opening the test labels.",
                "Live shadow evaluation against Sentinel telemetry, followed by monitored human-reviewed rollout.",
            ],
        },
    }
    destination = output_path or results_root / "walk_forward_evaluation.json"
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite an existing walk-forward report: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA_ROOT)
    parser.add_argument("--model-dir", type=Path, default=MODELS_ROOT)
    parser.add_argument("--results-dir", type=Path, default=RESULTS_ROOT)
    parser.add_argument("--output", type=Path, help="Write to a new report path without replacing an existing report.")
    args = parser.parse_args()
    default_output = args.results_dir / "walk_forward_evaluation.json"
    report = run_walk_forward(args.data_dir, args.model_dir, args.results_dir, args.output)
    print(json.dumps({"report": str(args.output or default_output), "models": report["models"]}, indent=2))


if __name__ == "__main__":
    main()
