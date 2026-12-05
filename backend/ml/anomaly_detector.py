"""Safe inference helpers for the trained NAB CPU Isolation Forest."""

import json
import logging
import math
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from .paths import MODEL_METADATA_PATH, MODEL_PATH, REPORTS_ROOT

logger = logging.getLogger("sentinel.ml")

ALIASES = {
    "cpu_percent": "cpu_percent",
    "memory_percent": "memory_percent",
    "api_latency_ms": "api_latency_ms",
    "error_rate": "error_rate",
    "http_5xx_rate_percent": "error_rate",
    "request_rate": "request_rate",
    "requests_per_second": "request_rate",
    "active_connections": "active_connections",
    "restart_count": "restart_count",
    "container_restart_count": "restart_count",
}
RANGES = {
    "cpu_percent": (0.0, 100.0),
    "memory_percent": (0.0, 100.0),
    "api_latency_ms": (0.0, float("inf")),
    "error_rate": (0.0, 100.0),
    "request_rate": (0.0, float("inf")),
    "active_connections": (0.0, float("inf")),
    "restart_count": (0.0, float("inf")),
}
THRESHOLDS = {
    "cpu_percent": (85.0, "CPU utilization is at least 85%"),
    "memory_percent": (90.0, "Memory utilization is at least 90%"),
    "api_latency_ms": (2000.0, "API latency is at least 2000 ms"),
    "error_rate": (5.0, "HTTP 5xx rate is at least 5%"),
    "restart_count": (3.0, "Container restart count is at least 3"),
}
_MODEL_CACHE: dict[Path, tuple[tuple[int, int, int, int], Any]] = {}
_MODEL_ERRORS: dict[Path, str] = {}


def validate_metrics(metrics: dict[str, Any]) -> dict[str, float]:
    if not isinstance(metrics, dict) or not metrics:
        raise ValueError("metrics must be a non-empty object")
    normalized: dict[str, float] = {}
    for name, value in metrics.items():
        if name not in ALIASES:
            raise ValueError(f"Unsupported metric: {name}")
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Metric {name} must be a finite number or null")
        number = float(value)
        canonical = ALIASES[name]
        low, high = RANGES[canonical]
        if not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f"Metric {name} is outside its valid range")
        if canonical in normalized and normalized[canonical] != number:
            raise ValueError(f"Conflicting aliases were provided for {canonical}")
        normalized[canonical] = number
    return normalized


def load_model(
    model_path: Path = MODEL_PATH,
    metadata_path: Path = MODEL_METADATA_PATH,
) -> Any | None:
    model_path = Path(model_path).resolve()
    metadata_path = Path(metadata_path).resolve()
    if not model_path.is_file():
        _MODEL_ERRORS[model_path] = "Model artifact does not exist"
        return None
    try:
        model_stat = model_path.stat()
        metadata_stat = metadata_path.stat()
        cache_key = (
            model_stat.st_mtime_ns,
            model_stat.st_size,
            metadata_stat.st_mtime_ns,
            metadata_stat.st_size,
        )
        cached = _MODEL_CACHE.get(model_path)
        if cached is not None and cached[0] == cache_key:
            return cached[1]

        metadata = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
        features = metadata.get("feature_names")
        if not isinstance(features, list) or not features or any(feature not in ALIASES for feature in features):
            raise ValueError("Model metadata has invalid feature_names")
        model = joblib.load(model_path)
        if not callable(getattr(model, "predict", None)) or not callable(getattr(model, "decision_function", None)):
            raise ValueError("Model artifact does not provide the required prediction interface")
        model_features = getattr(model, "feature_names_in_", None)
        if model_features is not None and list(model_features) != features:
            raise ValueError("Model feature names do not match its metadata")
        model_feature_count = getattr(model, "n_features_in_", None)
        if model_feature_count is not None and model_feature_count != len(features):
            raise ValueError("Model feature count does not match its metadata")
        _MODEL_CACHE[model_path] = (cache_key, model)
        _MODEL_ERRORS.pop(model_path, None)
        return model
    except Exception as error:
        _MODEL_ERRORS[model_path] = f"{type(error).__name__}: {error}"
        logger.exception("Could not load the Sentinel ML model at %s", model_path)
        return None


def _metadata(metadata_path: Path = MODEL_METADATA_PATH) -> dict[str, Any]:
    try:
        return json.loads(Path(metadata_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def get_model_status(
    model_path: Path = MODEL_PATH,
    metadata_path: Path = MODEL_METADATA_PATH,
) -> dict[str, Any]:
    model_path = Path(model_path).resolve()
    metadata_path = Path(metadata_path).resolve()
    model = load_model(model_path, metadata_path)
    metadata = _metadata(metadata_path)
    try:
        evaluation = json.loads((REPORTS_ROOT / "evaluation_report.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        evaluation = {}
    precision = evaluation.get("precision")
    recall = evaluation.get("recall")
    false_positive_rate = evaluation.get("false_positive_rate")
    quality_gate = (
        isinstance(precision, (int, float))
        and isinstance(recall, (int, float))
        and isinstance(false_positive_rate, (int, float))
        and precision >= 0.5
        and recall >= 0.5
        and false_positive_rate < 0.2
    )
    deployment_eligible = bool(metadata.get("deployment_eligible", False) and quality_gate)
    model_version = metadata.get("model_version") or str(metadata.get("training_data_sha256", "unknown"))[:12]
    return {
        "model_name": "IsolationForest",
        "model_status": "trained" if model is not None else "unavailable",
        "model_loaded": model is not None,
        "feature_names": metadata.get("feature_names", ["cpu_percent"]),
        "fallback_available": True,
        "load_error": _MODEL_ERRORS.get(Path(model_path)),
        "deployment_eligible": deployment_eligible,
        "readiness": "production_candidate" if deployment_eligible else "advisory",
        "readiness_reason": (
            "Model metadata approval and independent evaluation satisfy deployment quality gates."
            if deployment_eligible
            else "Model has not passed the configured evaluation quality gates; model-only alerts are advisory."
        ),
        "model_version": model_version,
    }


def get_model_info(
    model_path: Path = MODEL_PATH,
    metadata_path: Path = MODEL_METADATA_PATH,
) -> dict[str, Any]:
    model_path = Path(model_path).resolve()
    metadata_path = Path(metadata_path).resolve()
    return {
        **_metadata(metadata_path),
        "artifact_path": str(model_path),
        "artifact_exists": Path(model_path).is_file(),
        **get_model_status(model_path, metadata_path),
    }


def preprocess_metrics(metrics: dict[str, Any], feature_names: list[str] | None = None) -> pd.DataFrame | None:
    normalized = validate_metrics(metrics)
    features = feature_names or _metadata().get("feature_names", ["cpu_percent"])
    if any(feature not in normalized for feature in features):
        return None
    return pd.DataFrame([{feature: normalized[feature] for feature in features}], columns=features)


def _threshold_reasons(metrics: dict[str, float]) -> list[str]:
    return [
        message
        for feature, (threshold, message) in THRESHOLDS.items()
        if feature in metrics and metrics[feature] >= threshold
    ]


def get_anomaly_score(metrics: dict[str, Any], model_path: Path = MODEL_PATH) -> float | None:
    result = predict_anomaly(metrics, model_path=model_path)
    score = result["anomaly_score"]
    return float(score) if score is not None else None


def predict_anomaly(
    metrics: dict[str, Any],
    data_source: str = "live",
    model_path: Path = MODEL_PATH,
    metadata_path: Path = MODEL_METADATA_PATH,
) -> dict[str, Any]:
    if data_source not in {"live", "simulated"}:
        raise ValueError("data_source must be 'live' or 'simulated'")
    model_path = Path(model_path).resolve()
    metadata_path = Path(metadata_path).resolve()
    normalized = validate_metrics(metrics)
    reasons = _threshold_reasons(normalized)
    model = load_model(model_path, metadata_path)
    features = _metadata(metadata_path).get("feature_names", ["cpu_percent"])
    values = preprocess_metrics(normalized, features) if model is not None else None
    if model is None or values is None:
        status = get_model_status(model_path, metadata_path)
        return {
            "is_anomaly": bool(reasons),
            "model_anomaly": False,
            "anomaly_score": None,
            "model_name": "IsolationForest",
            "model_status": "unavailable" if model is None else "missing_features",
            "method": "threshold_fallback",
            "threshold_reasons": reasons,
            "missing_features": [feature for feature in features if feature not in normalized],
            "data_source": data_source,
            "deployment_eligible": status["deployment_eligible"],
            "alert_eligible": bool(reasons),
            "severity": "HIGH" if reasons else "NORMAL",
            "detection_reason": "; ".join(reasons) if reasons else "Threshold fallback; model feature unavailable.",
            "model_version": status["model_version"],
        }

    try:
        decision = float(model.decision_function(values)[0])
        model_anomaly = decision < 0
        anomaly_score = -decision
        if not math.isfinite(anomaly_score):
            raise ValueError("Model returned a non-finite anomaly score")
    except Exception as error:
        logger.exception("Sentinel ML prediction failed; using threshold fallback")
        _MODEL_ERRORS[Path(model_path)] = f"{type(error).__name__}: {error}"
        _MODEL_CACHE.pop(Path(model_path), None)
        status = get_model_status(model_path, metadata_path)
        return {
            "is_anomaly": bool(reasons),
            "model_anomaly": False,
            "anomaly_score": None,
            "model_name": "IsolationForest",
            "model_status": "prediction_error",
            "method": "threshold_fallback",
            "threshold_reasons": reasons,
            "missing_features": [],
            "data_source": data_source,
            "deployment_eligible": status["deployment_eligible"],
            "alert_eligible": bool(reasons),
            "severity": "HIGH" if reasons else "NORMAL",
            "detection_reason": "; ".join(reasons) if reasons else "Threshold fallback after model prediction error.",
            "model_version": status["model_version"],
        }
    status = get_model_status(model_path, metadata_path)
    alert_eligible = bool(reasons or (model_anomaly and status["deployment_eligible"]))
    return {
        "is_anomaly": bool(model_anomaly or reasons),
        "model_anomaly": model_anomaly,
        "anomaly_score": anomaly_score,
        "model_name": "IsolationForest",
        "model_status": "trained",
        "method": "isolation_forest+threshold" if reasons else "isolation_forest",
        "threshold_reasons": reasons,
        "missing_features": [],
        "data_source": data_source,
        "deployment_eligible": status["deployment_eligible"],
        "alert_eligible": alert_eligible,
        "severity": "HIGH" if reasons else "MEDIUM" if alert_eligible else "LOW" if model_anomaly else "NORMAL",
        "detection_reason": "; ".join(reasons) if reasons else "Model score is advisory and not alert-eligible." if model_anomaly else "No configured detector crossed its alert threshold.",
        "model_version": status["model_version"],
    }


def get_evaluation_report(reports_root: Path = REPORTS_ROOT) -> dict[str, Any]:
    path = Path(reports_root) / "evaluation_report.json"
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        baseline = {"status": "not_evaluated", "evaluation_type": None}
    project_results = Path(__file__).resolve().parents[2] / "results"
    try:
        baseline["optimization"] = json.loads((project_results / "final_evaluation.json").read_text(encoding="utf-8"))
        baseline["model_comparison"] = json.loads((project_results / "model_comparison.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        baseline["optimization"] = {"status": "not_evaluated"}
        baseline["model_comparison"] = {"status": "not_evaluated"}
    return baseline
