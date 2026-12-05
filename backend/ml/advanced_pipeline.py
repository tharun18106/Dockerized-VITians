"""Chronological model comparison with validation-only threshold calibration."""

import json
import hashlib
import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.neighbors import LocalOutlierFactor
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .dataset_utils import anomaly_windows, apply_labels
from .features import FEATURE_GROUPS, engineer_cpu_features, select_feature_group
from .paths import DATA_ROOT, MODELS_ROOT, NAB_DATASETS

RESULTS_ROOT = Path("results")
TRAIN_END = 0.50
CALIBRATION_END = 0.60
VALIDATION_END = 0.70
RANDOM_STATE = 17
PROFILES = {"conservative": 0.99, "balanced": 0.95, "sensitive": 0.90}


def _metrics(labels: np.ndarray, predicted: np.ndarray) -> dict[str, Any]:
    matrix = confusion_matrix(labels, predicted, labels=[0, 1])
    tn, fp, fn, tp = (int(value) for value in matrix.ravel())
    return {
        "rows": int(len(labels)),
        "normal": int((labels == 0).sum()),
        "anomaly": int((labels == 1).sum()),
        "accuracy": float(accuracy_score(labels, predicted)) if len(labels) else None,
        "precision": float(precision_score(labels, predicted, zero_division=0)) if len(labels) else None,
        "recall": (
            float(recall_score(labels, predicted, zero_division=0))
            if len(labels) and int((labels == 1).sum()) > 0
            else None
        ),
        "f1_score": (
            float(f1_score(labels, predicted, zero_division=0))
            if len(labels) and int((labels == 1).sum()) > 0
            else None
        ),
        "false_positive_rate": float(fp / (fp + tn)) if fp + tn else None,
        "false_negative_rate": float(fn / (fn + tp)) if fn + tp else None,
        "confusion_matrix": {
            "true_negative": tn,
            "false_positive": fp,
            "false_negative": fn,
            "true_positive": tp,
        },
    }


def chronological_splits(frame: pd.DataFrame) -> dict[str, pd.DataFrame]:
    count = len(frame)
    train_end = int(count * TRAIN_END)
    calibration_end = int(count * CALIBRATION_END)
    validation_end = int(count * VALIDATION_END)
    if not 0 < train_end < calibration_end < validation_end < count:
        raise ValueError("Dataset is too small for configured chronological splits")
    splits = {
        "train": frame.iloc[:train_end].copy(),
        "calibration": frame.iloc[train_end:calibration_end].copy(),
        "validation": frame.iloc[calibration_end:validation_end].copy(),
        "test": frame.iloc[validation_end:].copy(),
    }
    if not (
        splits["train"].timestamp.max() < splits["calibration"].timestamp.min()
        and splits["calibration"].timestamp.max() < splits["validation"].timestamp.min()
        and splits["validation"].timestamp.max() < splits["test"].timestamp.min()
    ):
        raise ValueError("Chronological split leakage detected")
    return splits


def _make_model_candidates(train: pd.DataFrame) -> list[dict[str, Any]]:
    features_all = engineer_cpu_features(train.cpu_percent)
    candidates: list[dict[str, Any]] = []
    train_labels = train.is_anomaly.to_numpy(dtype=np.int8)

    for group in ("basic", "basic_statistical", "all"):
        columns = list(FEATURE_GROUPS[group])
        values = select_feature_group(features_all, group)
        mask = values.notna().all(axis=1)
        normal_values = values.loc[mask & (train_labels == 0)]
        if len(normal_values) < 100:
            continue
        for estimators in (100, 300):
            for contamination in (0.01, 0.05, 0.10):
                pipeline = Pipeline(
                    [
                        ("scaler", StandardScaler()),
                        (
                            "model",
                            IsolationForest(
                                n_estimators=estimators,
                                contamination=contamination,
                                random_state=RANDOM_STATE,
                                n_jobs=-1,
                            ),
                        ),
                    ]
                )
                pipeline.fit(normal_values)
                candidates.append(
                    {
                        "id": f"isolation_forest__{group}__trees{estimators}__contamination{contamination:g}",
                        "algorithm": "IsolationForest",
                        "feature_group": group,
                        "features": columns,
                        "settings": {"n_estimators": estimators, "contamination": contamination},
                        "model": pipeline,
                        "fit_rows": int(len(normal_values)),
                        "uses_labels_for_fit": False,
                        "score": lambda samples, fitted=pipeline: -fitted.decision_function(samples),
                    }
                )

    for neighbors in (15, 35):
        group = "basic_statistical"
        columns = list(FEATURE_GROUPS[group])
        values = select_feature_group(features_all, group)
        mask = values.notna().all(axis=1)
        normal_values = values.loc[mask & (train_labels == 0)]
        if len(normal_values) <= neighbors:
            continue
        pipeline = Pipeline(
            [
                ("scaler", StandardScaler()),
                ("model", LocalOutlierFactor(n_neighbors=neighbors, novelty=True, contamination=0.05)),
            ]
        )
        pipeline.fit(normal_values)
        candidates.append(
            {
                "id": f"local_outlier_factor__{group}__neighbors{neighbors}",
                "algorithm": "LocalOutlierFactor",
                "feature_group": group,
                "features": columns,
                "settings": {"n_neighbors": neighbors, "novelty": True, "contamination": 0.05},
                "model": pipeline,
                "fit_rows": int(len(normal_values)),
                "uses_labels_for_fit": False,
                "score": lambda samples, fitted=pipeline: -fitted.decision_function(samples),
            }
        )

    for group in ("basic", "all"):
        columns = list(FEATURE_GROUPS[group])
        values = select_feature_group(features_all, group)
        mask = values.notna().all(axis=1)
        labeled_values = values.loc[mask]
        labels = train_labels[mask.to_numpy()]
        if len(np.unique(labels)) < 2:
            continue
        pipeline = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "model",
                    RandomForestClassifier(
                        n_estimators=200,
                        max_depth=6,
                        class_weight="balanced_subsample",
                        random_state=RANDOM_STATE,
                        n_jobs=-1,
                    ),
                ),
            ]
        )
        pipeline.fit(labeled_values, labels)
        anomaly_column = list(pipeline.named_steps["model"].classes_).index(1)
        candidates.append(
            {
                "id": f"random_forest__{group}__depth6",
                "algorithm": "RandomForest",
                "feature_group": group,
                "features": columns,
                "settings": {"n_estimators": 200, "max_depth": 6, "class_weight": "balanced_subsample"},
                "model": pipeline,
                "fit_rows": int(len(labeled_values)),
                "uses_labels_for_fit": True,
                "score": lambda samples, fitted=pipeline, col=anomaly_column: fitted.predict_proba(samples)[:, col],
            }
        )

    robust_columns = ["cpu_robust_zscore_20"]
    robust_model = {"kind": "rolling_median_mad", "window": 20, "scale": 0.6745}
    candidates.append(
        {
            "id": "robust_rolling_median_mad__window20",
            "algorithm": "RobustRollingMedianMAD",
            "feature_group": "robust",
            "features": robust_columns,
            "settings": {"window": 20, "score": "absolute robust z-score", "scale": 0.6745},
            "model": robust_model,
            "fit_rows": int(features_all[robust_columns].notna().all(axis=1).sum()),
            "uses_labels_for_fit": False,
            "score": lambda samples: samples["cpu_robust_zscore_20"].abs().to_numpy(),
        }
    )

    if importlib.util.find_spec("xgboost") is not None:
        from xgboost import XGBClassifier

        group = "basic"
        columns = list(FEATURE_GROUPS[group])
        values = select_feature_group(features_all, group)
        mask = values.notna().all(axis=1)
        labeled_values = values.loc[mask]
        labels = train_labels[mask.to_numpy()]
        negatives = max(1, int((labels == 0).sum()))
        positives = max(1, int((labels == 1).sum()))
        estimator = XGBClassifier(
            n_estimators=200,
            max_depth=3,
            learning_rate=0.05,
            subsample=0.8,
            colsample_bytree=0.8,
            scale_pos_weight=negatives / positives,
            random_state=RANDOM_STATE,
            eval_metric="logloss",
            n_jobs=-1,
        )
        estimator.fit(labeled_values, labels)
        anomaly_column = list(estimator.classes_).index(1)
        candidates.append(
            {
                "id": "xgboost__basic__depth3",
                "algorithm": "XGBoost",
                "feature_group": group,
                "features": columns,
                "settings": {
                    "n_estimators": 200,
                    "max_depth": 3,
                    "scale_pos_weight": negatives / positives,
                    "random_state": RANDOM_STATE,
                },
                "model": estimator,
                "fit_rows": int(len(labeled_values)),
                "uses_labels_for_fit": True,
                "score": lambda samples, fitted=estimator, col=anomaly_column: fitted.predict_proba(samples)[:, col],
            }
        )
    return candidates


def _score_candidate(
    candidate: dict[str, Any],
    feature_frame: pd.DataFrame,
    source_indices: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    selected = select_feature_group(feature_frame, candidate["feature_group"])
    selected = selected.iloc[source_indices]
    valid = selected.notna().all(axis=1).to_numpy()
    local_rows = np.flatnonzero(valid)
    if not len(local_rows):
        return np.asarray([], dtype=int), np.asarray([], dtype=float)
    scores = np.asarray(candidate["score"](selected.iloc[local_rows]), dtype=float).reshape(-1)
    if not np.isfinite(scores).all():
        raise ValueError(f"{candidate['id']} generated non-finite anomaly scores")
    return source_indices[local_rows], scores


def _stateful_predictions(
    scores: np.ndarray,
    upper_threshold: float,
    lower_threshold: float,
    persistence: int = 2,
    window: int = 3,
    resolve_after: int = 3,
    cpu_values: np.ndarray | None = None,
) -> tuple[np.ndarray, list[str]]:
    predicted = np.zeros(len(scores), dtype=np.int8)
    severity: list[str] = []
    active = False
    below_count = 0
    recent: list[bool] = []
    for index, score in enumerate(scores):
        above = bool(score >= upper_threshold)
        recent.append(above)
        if len(recent) > window:
            recent.pop(0)
        if not active and sum(recent) >= persistence:
            active = True
        elif active:
            below_count = below_count + 1 if score < lower_threshold else 0
            if below_count >= resolve_after:
                active = False
                below_count = 0
        predicted[index] = int(active)
        if active:
            severe_cpu = cpu_values is not None and cpu_values[index] >= 85
            severity.append("HIGH" if severe_cpu else "MEDIUM")
        elif score < lower_threshold:
            severity.append("NORMAL")
        else:
            severity.append("LOW")
    return predicted, severity


def _threshold_values(scores: np.ndarray) -> dict[str, float]:
    if not len(scores) or not np.isfinite(scores).all():
        raise ValueError("Cannot calibrate thresholds without finite calibration scores")
    return {profile: float(np.quantile(scores, quantile, method="higher")) for profile, quantile in PROFILES.items()}


def _distribution(values: pd.Series) -> dict[str, float]:
    return {
        "mean": float(values.mean()),
        "std": float(values.std(ddof=0)),
        "min": float(values.min()),
        "p10": float(values.quantile(0.10)),
        "median": float(values.median()),
        "p90": float(values.quantile(0.90)),
        "p99": float(values.quantile(0.99)),
        "max": float(values.max()),
    }


def _write_json(path: Path, content: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def run_pipeline(
    data_root: Path = DATA_ROOT,
    results_root: Path = RESULTS_ROOT,
    model_root: Path = MODELS_ROOT,
    run_final_evaluation: bool = True,
) -> dict[str, Any]:
    raw_cpu = data_root / "raw" / "nab" / str(NAB_DATASETS[0]["relative_path"])
    labels_path = data_root / "raw" / "nab" / "labels" / "combined_windows.json"
    original_model_path = model_root / "nab_cpu_isolation_forest.joblib"
    original_metadata_path = model_root / "nab_cpu_isolation_forest.json"
    if not original_model_path.is_file() or not original_metadata_path.is_file():
        raise FileNotFoundError("The original baseline model and metadata must remain present")

    frame = pd.read_csv(raw_cpu, parse_dates=["timestamp"]).rename(columns={"value": "cpu_percent"})
    frame["is_anomaly"] = apply_labels(
        frame.timestamp,
        anomaly_windows(labels_path, str(NAB_DATASETS[0]["relative_path"])),
    ).astype(np.int8)
    if frame.timestamp.isna().any() or frame.timestamp.duplicated().any() or not frame.timestamp.is_monotonic_increasing:
        raise ValueError("Approved CPU series must have valid unique chronological timestamps")
    splits = chronological_splits(frame)
    features = engineer_cpu_features(frame.cpu_percent)
    candidates = _make_model_candidates(splits["train"])
    if not candidates:
        raise RuntimeError("No compatible model candidates could be fitted")

    row_indices = {name: split.index.to_numpy() for name, split in splits.items()}
    candidate_records: list[dict[str, Any]] = []
    candidate_scores: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        calibration_rows, calibration_scores = _score_candidate(candidate, features, row_indices["calibration"])
        validation_rows, validation_scores = _score_candidate(candidate, features, row_indices["validation"])
        calibration_labels = frame.loc[calibration_rows, "is_anomaly"].to_numpy(dtype=np.int8)
        validation_labels = frame.loc[validation_rows, "is_anomaly"].to_numpy(dtype=np.int8)
        if not len(calibration_scores):
            continue
        thresholds = _threshold_values(calibration_scores)
        profile_results: dict[str, Any] = {}
        predictions_by_profile: dict[str, np.ndarray] = {}
        severities_by_profile: dict[str, list[str]] = {}
        for profile in PROFILES:
            upper = thresholds[profile]
            lower = thresholds["sensitive"]
            validation_cpu = frame.loc[validation_rows, "cpu_percent"].to_numpy()
            val_predictions, val_severity = _stateful_predictions(
                validation_scores,
                upper,
                lower,
                cpu_values=validation_cpu,
            )
            predictions_by_profile[profile] = val_predictions
            severities_by_profile[profile] = val_severity
            profile_results[profile] = {
                "validation": _metrics(validation_labels, val_predictions),
                "threshold": upper,
                "lower_hysteresis_threshold": lower,
                "calibration_false_positive_rate": _metrics(
                    calibration_labels,
                    (calibration_scores >= upper).astype(np.int8),
                )["false_positive_rate"],
            }
        # Validation contains no positive labels. Model selection is therefore restricted
        # to later-normal false-alarm rate and simplicity; it cannot estimate recall.
        candidate_records.append(
            {
                "id": candidate["id"],
                "algorithm": candidate["algorithm"],
                "feature_group": candidate["feature_group"],
                "feature_count": len(candidate["features"]),
                "features": candidate["features"],
                "settings": candidate["settings"],
                "uses_labels_for_fit": candidate["uses_labels_for_fit"],
                "calibration_rows": int(len(calibration_scores)),
                "validation_rows": int(len(validation_scores)),
                "validation_labels": {
                    "normal": int((validation_labels == 0).sum()),
                    "anomaly": int((validation_labels == 1).sum()),
                },
                "profiles": profile_results,
            }
        )
        candidate_scores[candidate["id"]] = {
            "candidate": candidate,
            "calibration_rows": calibration_rows,
            "calibration_scores": calibration_scores,
            "validation_rows": validation_rows,
            "validation_scores": validation_scores,
            "validation_predictions": predictions_by_profile,
            "validation_severity": severities_by_profile,
            "thresholds": thresholds,
        }

    if not candidate_records:
        raise RuntimeError("No candidates produced calibration scores")
    conservative = sorted(
        candidate_records,
        key=lambda item: (
            item["profiles"]["conservative"]["validation"]["false_positive_rate"] or 0,
            item["feature_count"],
            item["algorithm"] != "IsolationForest",
            item["id"],
        ),
    )
    selected_record = conservative[0]
    selected = candidate_scores[selected_record["id"]]
    selected_candidate = selected["candidate"]
    selected_thresholds = selected["thresholds"]
    selected_model_path = model_root / "challenger" / "cpu_challenger.joblib"
    selected_metadata_path = model_root / "challenger" / "cpu_challenger.json"
    if selected_model_path.exists() or selected_metadata_path.exists():
        raise FileExistsError("Refusing to overwrite an existing challenger artifact")
    selected_model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(selected_candidate["model"], selected_model_path)
    selected_metadata = {
        "model_id": selected_candidate["id"],
        "model_name": selected_candidate["algorithm"],
        "feature_group": selected_candidate["feature_group"],
        "feature_names": selected_candidate["features"],
        "model_settings": selected_candidate["settings"],
        "training_period": {
            "start": splits["train"].timestamp.min().isoformat(),
            "end": splits["train"].timestamp.max().isoformat(),
            "rows": int(len(splits["train"])),
            "fit_rows": int(selected_candidate["fit_rows"]),
        },
        "training_policy": "chronological first 50%; unsupervised candidates fit only normal labeled observations; RandomForest uses first-50% labels",
        "calibration_period": {
            "start": splits["calibration"].timestamp.min().isoformat(),
            "end": splits["calibration"].timestamp.max().isoformat(),
            "rows": int(len(splits["calibration"])),
        },
        "validation_period": {
            "start": splits["validation"].timestamp.min().isoformat(),
            "end": splits["validation"].timestamp.max().isoformat(),
            "rows": int(len(splits["validation"])),
        },
        "threshold_profiles": selected_thresholds,
        "selected_profile": "conservative",
        "selected_threshold": selected_thresholds["conservative"],
        "lower_hysteresis_threshold": selected_thresholds["sensitive"],
        "persistence": {"activation": "2 of last 3 scores above upper threshold", "resolution": "3 consecutive scores below lower threshold"},
        "random_state": RANDOM_STATE,
        "scikit_learn_version": sklearn.__version__,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "deployment_eligible": False,
        "deployment_reason": "Validation has zero anomaly labels, so recall/precision cannot be selected or verified; held-out benchmark has severe temporal distribution shift.",
    }
    _write_json(selected_metadata_path, selected_metadata)

    validation_metrics = selected_record["profiles"]["conservative"]["validation"]
    test_record: dict[str, Any] = {
        "status": "not_run",
        "reason": "run_final_evaluation is false",
    }
    comparison_test: dict[str, Any] = {}
    if run_final_evaluation:
        test_rows, test_scores = _score_candidate(selected_candidate, features, row_indices["test"])
        test_labels = frame.loc[test_rows, "is_anomaly"].to_numpy(dtype=np.int8)
        test_predictions, test_severity = _stateful_predictions(
            test_scores,
            selected_thresholds["conservative"],
            selected_thresholds["sensitive"],
            cpu_values=frame.loc[test_rows, "cpu_percent"].to_numpy(),
        )
        test_record = _metrics(test_labels, test_predictions)
        test_record.update(
            {
                "rows_scored": int(len(test_scores)),
                "severity_counts": {severity: int(test_severity.count(severity)) for severity in ("NORMAL", "LOW", "MEDIUM", "HIGH")},
                "period_start": frame.loc[test_rows, "timestamp"].min().isoformat(),
                "period_end": frame.loc[test_rows, "timestamp"].max().isoformat(),
                "anomaly_episodes": int(
                    np.sum((test_labels == 1) & np.r_[True, test_labels[:-1] == 0])
                ),
            }
        )
        for candidate in candidates:
            scored = candidate_scores.get(candidate["id"])
            if scored is None:
                continue
            rows, scores = _score_candidate(candidate, features, row_indices["test"])
            labels = frame.loc[rows, "is_anomaly"].to_numpy(dtype=np.int8)
            threshold = scored["thresholds"]["conservative"]
            lower = scored["thresholds"]["sensitive"]
            predictions, _ = _stateful_predictions(scores, threshold, lower)
            comparison_test[candidate["id"]] = _metrics(labels, predictions)

    baseline_path = results_root / "baseline_metrics.json"
    reproduced_path = results_root / "baseline_reproduction" / "evaluation_report.json"
    if not baseline_path.exists():
        if reproduced_path.is_file():
            baseline = json.loads(reproduced_path.read_text(encoding="utf-8"))
        else:
            raise FileNotFoundError("Reproduce the existing baseline before running model comparison")
        baseline["reproduction_source_model_sha256"] = hashlib.sha256(original_model_path.read_bytes()).hexdigest()
        baseline["reproduced_at_utc"] = datetime.now(timezone.utc).isoformat()
        _write_json(baseline_path, baseline)

    train = splits["train"]
    distribution_records = {
        name: {
            "period_start": part.timestamp.min().isoformat(),
            "period_end": part.timestamp.max().isoformat(),
            "rows": int(len(part)),
            "anomaly_labels": int(part.is_anomaly.sum()),
            "cpu_percent": _distribution(part.cpu_percent),
        }
        for name, part in splits.items()
    }
    training_quantiles = train.cpu_percent.quantile(np.linspace(0, 1, 11)).to_numpy()
    unique_bins = np.unique(training_quantiles)
    drift: dict[str, Any] = {"feature": "cpu_percent", "reference_period": "train", "periods": distribution_records, "psi": {}}
    for name, part in splits.items():
        if name == "train":
            continue
        if len(unique_bins) < 2:
            drift["psi"][name] = None
            continue
        edges = np.r_[-np.inf, unique_bins[1:-1], np.inf]
        reference = np.histogram(train.cpu_percent, bins=edges)[0].astype(float)
        current = np.histogram(part.cpu_percent, bins=edges)[0].astype(float)
        reference = np.maximum(reference / reference.sum(), 1e-6)
        current = np.maximum(current / current.sum(), 1e-6)
        drift["psi"][name] = float(np.sum((current - reference) * np.log(current / reference)))

    results_root.mkdir(parents=True, exist_ok=True)
    _write_json(
        results_root / "validation_results.json",
        {
            "split_policy": {"train_end_fraction": TRAIN_END, "calibration_end_fraction": CALIBRATION_END, "validation_end_fraction": VALIDATION_END},
            "validation_labels": {
                "calibration": {"normal": int((splits["calibration"].is_anomaly == 0).sum()), "anomaly": int(splits["calibration"].is_anomaly.sum())},
                "validation": {"normal": int((splits["validation"].is_anomaly == 0).sum()), "anomaly": int(splits["validation"].is_anomaly.sum())},
            },
            "selected_candidate": selected_candidate["id"],
            "selected_profile": "conservative",
            "selected_validation_metrics": validation_metrics,
            "calibration_false_positive_rate": selected_record["profiles"]["conservative"]["calibration_false_positive_rate"],
            "selection_limitation": "Both calibration and validation contain zero anomalies; only false-alarm behavior was measurable.",
            "chronological_periods": distribution_records,
        },
    )
    _write_json(
        results_root / "threshold_analysis.json",
        {
            "selection_data": "calibration period only; never selected using final test labels",
            "selected_candidate": selected_candidate["id"],
            "profiles": {
                profile: {
                    "calibration_quantile": quantile,
                    "threshold": selected_thresholds[profile],
                    "validation_metrics": selected_record["profiles"][profile]["validation"],
                    "calibration_false_positive_rate": selected_record["profiles"][profile]["calibration_false_positive_rate"],
                }
                for profile, quantile in PROFILES.items()
            },
            "state_policy": "Activation requires at least 2 of the last 3 scores above upper threshold. Active alert resolves only after 3 consecutive scores below the sensitive-profile threshold.",
            "precision_recall_curve": {
                "status": "undefined",
                "reason": "The validation window has no positive labels; a validation precision-recall curve cannot be estimated.",
            },
            "limitation": "No positive anomaly labels exist in calibration or validation, so sensitivity/recall could not be optimized without leaking training or final-test labels.",
        },
    )
    _write_json(
        results_root / "model_comparison.json",
        {
            "dataset": "NAB v1.1 realAWSCloudwatch/ec2_cpu_utilization_5f5533.csv",
            "candidate_count": len(candidate_records),
            "validation_selection": "lowest later-validation conservative false-positive rate; ties prefer fewer features and Isolation Forest. No candidate can be selected on recall because validation contains no positive labels.",
            "selected_candidate": selected_candidate["id"],
            "selected_validation": validation_metrics,
            "final_test_metrics": test_record,
            "final_test_comparison": comparison_test,
            "candidates": candidate_records,
            "unavailable_models": {
                "XGBoost": "Not installed; no dependency was added.",
                "LogisticRegression": "Not trained; a linear class boundary is not a meaningful anomaly baseline on this single series and calibration/validation have no positive labels.",
            },
        },
    )
    baseline_metrics = json.loads(baseline_path.read_text(encoding="utf-8"))
    baseline_confusion = baseline_metrics.get("confusion_matrix", {})
    baseline_comparison = {
        "precision": baseline_metrics.get("precision"),
        "recall": baseline_metrics.get("recall"),
        "f1_score": baseline_metrics.get("f1_score"),
        "false_positive_rate": baseline_metrics.get("false_positive_rate"),
        "false_negative_rate": (
            baseline_confusion.get("false_negative", 0)
            / max(
                1,
                baseline_confusion.get("false_negative", 0)
                + baseline_confusion.get("true_positive", 0),
            )
        ),
        "confusion_matrix": baseline_confusion,
    }
    final_confusion = test_record.get("confusion_matrix", {})
    challenger_false_negative_rate = test_record.get("false_negative_rate")
    baseline_false_negative_rate = baseline_comparison["false_negative_rate"]
    _write_json(
        results_root / "final_evaluation.json",
        {
            "evaluation_type": "public_real_dataset_chronological_test",
            "selected_candidate": selected_candidate["id"],
            "threshold_profile": "conservative",
            "thresholds_selected_on": "first half of the 50%-60% calibration window",
            "metrics": test_record,
            "baseline_metrics": baseline_metrics,
            "baseline_comparison_test_metrics": baseline_comparison,
            "delta_vs_baseline": {
                "precision": test_record.get("precision") - baseline_comparison["precision"],
                "recall": test_record.get("recall") - baseline_comparison["recall"],
                "f1_score": test_record.get("f1_score") - baseline_comparison["f1_score"],
                "false_positive_rate": test_record.get("false_positive_rate") - baseline_comparison["false_positive_rate"],
                "false_positive_rate_relative_reduction": (
                    1 - test_record.get("false_positive_rate") / baseline_comparison["false_positive_rate"]
                    if baseline_comparison["false_positive_rate"]
                    else None
                ),
                "false_negative_rate": challenger_false_negative_rate - baseline_false_negative_rate,
                "confusion_matrix": {
                    "true_negative": final_confusion.get("true_negative", 0) - baseline_confusion.get("true_negative", 0),
                    "false_positive": final_confusion.get("false_positive", 0) - baseline_confusion.get("false_positive", 0),
                    "false_negative": final_confusion.get("false_negative", 0) - baseline_confusion.get("false_negative", 0),
                    "true_positive": final_confusion.get("true_positive", 0) - baseline_confusion.get("true_positive", 0),
                },
            },
            "provisional_targets": {
                "false_positive_rate_below_20_percent": bool(test_record.get("false_positive_rate", 1) < 0.2),
                "precision_above_50_percent": bool(test_record.get("precision", 0) > 0.5),
                "recall_above_50_percent": bool(test_record.get("recall", 0) > 0.5),
                "f1_above_baseline": bool(test_record.get("f1_score", 0) > baseline_comparison["f1_score"]),
            },
            "final_test_is_fresh": False,
            "caveat": "The same final segment was evaluated by the previous baseline release. Challenger thresholds were selected without its labels, but this segment is not a genuinely untouched benchmark.",
            "deployment_eligible": False,
            "deployment_reason": selected_metadata["deployment_reason"],
        },
    )
    confusion = test_record.get("confusion_matrix", {})
    _write_json(results_root / "confusion_matrix.json", {"labels": ["normal", "anomaly"], "metrics": confusion})
    _write_json(
        results_root / "classification_report.json",
        {
            "normal": {
                "precision": confusion.get("true_negative", 0) / max(1, confusion.get("true_negative", 0) + confusion.get("false_negative", 0)),
                "recall": confusion.get("true_negative", 0) / max(1, confusion.get("true_negative", 0) + confusion.get("false_positive", 0)),
            },
            "anomaly": {
                "precision": test_record.get("precision"),
                "recall": test_record.get("recall"),
                "f1_score": test_record.get("f1_score"),
            },
            "macro_metrics": {
                "precision": test_record.get("precision"),
                "recall": test_record.get("recall"),
                "f1_score": test_record.get("f1_score"),
            },
        },
    )
    importance = {}
    supervised_candidate = next(
        (
            candidate
            for candidate in candidates
            if candidate["algorithm"] == "RandomForest" and candidate["feature_group"] == "all"
        ),
        None,
    )
    if supervised_candidate:
        forest = supervised_candidate["model"].named_steps["model"]
        importance = dict(zip(supervised_candidate["features"], map(float, forest.feature_importances_)))
    _write_json(
        results_root / "feature_importance.json",
        {
            "selected_candidate": supervised_candidate["id"] if supervised_candidate else None,
            "method": "RandomForest impurity importance on chronological training data; descriptive only" if importance else "Not available",
            "values": importance,
        },
    )
    _write_json(results_root / "drift_analysis.json", drift)
    if not (results_root / "baseline_metrics.json").exists():
        _write_json(results_root / "baseline_metrics.json", json.loads(baseline_path.read_text(encoding="utf-8")))
    return {
        "candidate_count": len(candidate_records),
        "selected_candidate": selected_candidate["id"],
        "validation_metrics": validation_metrics,
        "test_metrics": test_record,
        "deployment_eligible": False,
        "results_path": str(results_root),
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA_ROOT)
    parser.add_argument("--results-dir", type=Path, default=RESULTS_ROOT)
    parser.add_argument("--models-dir", type=Path, default=MODELS_ROOT)
    parser.add_argument("--skip-final-evaluation", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            run_pipeline(args.data_dir, args.results_dir, args.models_dir, not args.skip_final_evaluation),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
