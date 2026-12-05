"""Canonical telemetry units, validation, drift summaries, and event metrics."""

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class MetricDefinition:
    unit: str
    minimum: float
    maximum: float | None = None
    model_feature: str | None = None
    alert_threshold: float | None = None
    alert_direction: str = "above"


METRIC_DEFINITIONS = {
    "cpu_utilization": MetricDefinition("%", 0, 100, model_feature="cpu_percent", alert_threshold=90),
    "memory_utilization": MetricDefinition("%", 0, 100, alert_threshold=90),
    "disk_utilization": MetricDefinition("%", 0, 100, alert_threshold=95),
    "disk_read_bytes_per_second": MetricDefinition("bytes/s", 0),
    "disk_write_bytes_per_second": MetricDefinition("bytes/s", 0),
    "network_receive_bytes_per_second": MetricDefinition("bytes/s", 0),
    "network_transmit_bytes_per_second": MetricDefinition("bytes/s", 0),
    "api_response_latency_ms": MetricDefinition("ms", 0, alert_threshold=1000),
    "api_p95_latency_ms": MetricDefinition("ms", 0),
    "http_4xx_rate": MetricDefinition("%", 0, 100),
    "http_error_rate": MetricDefinition("%", 0, 100, alert_threshold=5),
    "request_rate": MetricDefinition("requests/s", 0),
    "service_availability": MetricDefinition("ratio", 0, 1, alert_threshold=1, alert_direction="below"),
}


def validate_observation_values(
    metric_name: str,
    metric_value: float | None,
    unit: str,
) -> None:
    definition = METRIC_DEFINITIONS.get(metric_name)
    if definition is None:
        raise ValueError(f"Unsupported metric_name: {metric_name}")
    if unit != definition.unit:
        raise ValueError(f"{metric_name} requires unit {definition.unit}")
    if metric_value is None:
        return
    if not np.isfinite(metric_value):
        raise ValueError("metric_value must be finite")
    if metric_value < definition.minimum:
        raise ValueError(f"{metric_name} must be >= {definition.minimum} {definition.unit}")
    if definition.maximum is not None and metric_value > definition.maximum:
        raise ValueError(f"{metric_name} must be <= {definition.maximum} {definition.unit}")


def threshold_explanation(metric_name: str, metric_value: float | None) -> str | None:
    definition = METRIC_DEFINITIONS[metric_name]
    if metric_value is None or definition.alert_threshold is None:
        return None
    crossed = (
        metric_value < definition.alert_threshold
        if definition.alert_direction == "below"
        else metric_value >= definition.alert_threshold
    )
    if not crossed:
        return None
    operator = "<" if definition.alert_direction == "below" else ">="
    return f"{metric_name}={metric_value:g} {definition.unit} crossed advisory rule {operator} {definition.alert_threshold:g} {definition.unit}"


def robust_metric_score(metric_value: float | None, reference: list[float]) -> float | None:
    if metric_value is None or len(reference) < 20:
        return None
    values = np.asarray(reference, dtype=float)
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    scale = 1.4826 * mad
    if scale == 0:
        scale = float(np.std(values))
    if scale == 0:
        scale = max(abs(median) * 0.01, 1e-9)
    return float((metric_value - median) / scale)


def metric_anomaly_explanation(
    metric_name: str,
    metric_value: float | None,
    reference: list[float],
) -> tuple[float | None, str | None]:
    threshold_reason = threshold_explanation(metric_name, metric_value)
    if threshold_reason is not None:
        return robust_metric_score(metric_value, reference), threshold_reason
    if METRIC_DEFINITIONS[metric_name].alert_threshold is not None:
        return robust_metric_score(metric_value, reference), None
    score = robust_metric_score(metric_value, reference)
    if score is not None and abs(score) >= 5:
        return score, f"{metric_name} robust z-score {score:.2f} exceeded the advisory |z| >= 5 rule for this metric and service."
    return score, None


def population_stability_index(reference: list[float], current: list[float], bins: int = 10) -> float | None:
    reference_values = np.asarray(reference, dtype=float)
    current_values = np.asarray(current, dtype=float)
    if len(reference_values) < 2 or not len(current_values):
        return None
    quantiles = np.unique(np.quantile(reference_values, np.linspace(0, 1, bins + 1)))
    if len(quantiles) < 2:
        return 0.0 if np.allclose(reference_values, current_values) else None
    edges = np.r_[-np.inf, quantiles[1:-1], np.inf]
    reference_counts = np.histogram(reference_values, bins=edges)[0].astype(float)
    current_counts = np.histogram(current_values, bins=edges)[0].astype(float)
    reference_share = np.maximum(reference_counts / reference_counts.sum(), 1e-6)
    current_share = np.maximum(current_counts / current_counts.sum(), 1e-6)
    return float(np.sum((current_share - reference_share) * np.log(current_share / reference_share)))


def incident_event_metrics(
    feedback: list[dict[str, Any]],
    duplicate_alerts: int = 0,
    service_exposure_days: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compute reviewed-event metrics; do not infer missing negatives from unreviewed traffic."""
    counts = {name: 0 for name in ("true_positive", "false_positive", "missed_incident", "uncertain", "under_investigation")}
    detection_delays: list[float] = []
    for item in feedback:
        classification = item["classification"]
        counts[classification] += 1
        prediction_time = item.get("prediction_timestamp")
        occurrence_time = item.get("incident_occurred_at")
        if classification == "true_positive" and prediction_time and occurrence_time:
            delay = (prediction_time - occurrence_time).total_seconds()
            detection_delays.append(max(0.0, delay))
    tp, fp, missed = counts["true_positive"], counts["false_positive"], counts["missed_incident"]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + missed) if tp + missed else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else None
    false_alerts_by_service: dict[str, int] = {}
    for item in feedback:
        service_id = item.get("service_id")
        if service_id and item["classification"] == "false_positive":
            false_alerts_by_service[service_id] = false_alerts_by_service.get(service_id, 0) + 1
    false_alerts_per_service_day = {
        service: count / exposure_days
        for service, count in false_alerts_by_service.items()
        if (exposure_days := (service_exposure_days or {}).get(service, 0)) > 0
    }
    return {
        "unit": "reviewed_incident_events",
        "review_counts": counts,
        "incident_precision": precision,
        "incident_recall": recall,
        "incident_f1": f1,
        "missed_incidents": missed,
        "mean_detection_delay_seconds": float(np.mean(detection_delays)) if detection_delays else None,
        "false_alerts_per_service_day": false_alerts_per_service_day,
        "duplicate_alerts_suppressed": duplicate_alerts,
        "observation_level": {
            "precision": None,
            "recall": None,
            "f1": None,
            "false_positive_rate": None,
            "false_negative_rate": None,
            "pr_auc": None,
            "reason": "Human event feedback is sparse and does not provide exhaustive pointwise ground-truth labels; unreviewed observations are not treated as negatives.",
        },
        "pr_auc": None,
        "pr_auc_reason": "PR-AUC requires exhaustive labeled observations and continuous scores; sparse event feedback is insufficient.",
    }
