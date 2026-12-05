"""Evidence-based, deterministic Root Cause Analysis (RCA) correlation engine."""

from datetime import datetime, timezone
from typing import Any


def _iso(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    dt = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return dt.isoformat()


def _is_abnormal(metric_name: str, value: float) -> bool:
    if metric_name == "cpu_utilization":
        return value >= 85.0
    if metric_name == "memory_utilization":
        return value >= 90.0
    if metric_name == "disk_utilization":
        return value >= 95.0
    if metric_name in {"api_response_latency_ms", "api_p95_latency_ms"}:
        return value >= 1000.0
    if metric_name == "http_error_rate":
        return value >= 5.0
    if metric_name == "service_availability":
        return value < 1.0
    if metric_name in {"disk_read_bytes_per_second", "disk_write_bytes_per_second"}:
        return value >= 50_000_000.0
    if metric_name in {"network_receive_bytes_per_second", "network_transmit_bytes_per_second"}:
        return value >= 50_000_000.0
    return False


def correlate_and_investigate(
    *,
    service: str,
    kind: str,
    evidence: dict[str, Any],
    observations: list[dict[str, Any]],
    drift_events: list[dict[str, Any]],
    logs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Correlate valid on-time telemetry, ADWIN drift, and logs into facts vs hypotheses."""
    valid_obs: list[dict[str, Any]] = []
    missing_count = 0
    stale_count = 0
    for obs in observations:
        status = obs.get("observation_status", "on_time")
        val = obs.get("metric_value")
        if val is None or status == "missing":
            missing_count += 1
            continue
        if status in {"delayed", "stale"}:
            stale_count += 1
            continue
        valid_obs.append(obs)

    valid_obs.sort(key=lambda item: _iso(item.get("timestamp")) or "")
    abnormal_obs = [
        obs for obs in valid_obs if _is_abnormal(str(obs.get("metric_name")), float(obs["metric_value"]))
    ]
    earliest_abnormal = abnormal_obs[0] if abnormal_obs else None

    latest_by_metric: dict[str, dict[str, Any]] = {}
    for obs in valid_obs:
        latest_by_metric[str(obs["metric_name"])] = obs

    observed_facts: dict[str, Any] = {
        metric: {
            "value": item["metric_value"],
            "unit": item.get("unit"),
            "scope": item.get("scope", "unknown"),
            "timestamp": _iso(item.get("timestamp")),
        }
        for metric, item in sorted(latest_by_metric.items())
    }

    abnormal_metrics = {str(obs["metric_name"]) for obs in abnormal_obs}
    if evidence.get("cpu_percent") is not None and float(evidence["cpu_percent"]) >= 85.0:
        abnormal_metrics.add("cpu_utilization")
    if evidence.get("memory_percent") is not None and float(evidence["memory_percent"]) >= 90.0:
        abnormal_metrics.add("memory_utilization")
    if evidence.get("api_latency_ms") is not None and float(evidence["api_latency_ms"]) >= 1000.0:
        abnormal_metrics.add("api_response_latency_ms")
    if evidence.get("error_rate") is not None and float(evidence["error_rate"]) >= 5.0:
        abnormal_metrics.add("http_error_rate")

    has_drift = len(drift_events) > 0
    has_service_failure = bool(
        {"http_error_rate", "service_availability", "api_response_latency_ms", "api_p95_latency_ms"}
        & abnormal_metrics
        or kind in {"api_failure", "high_latency", "database_unavailable"}
    )

    possible_causes: list[str] = []
    alternative_explanations: list[str] = []
    contributing_factors: list[str] = sorted(abnormal_metrics)

    if not abnormal_metrics and not has_drift and not logs:
        confidence = "insufficient_evidence"
        possible_causes.append("Insufficient valid on-time telemetry to establish a contributing cause.")
        alternative_explanations.append("Transient spike, missing/stale telemetry, or unmonitored downstream dependency.")
    else:
        if "cpu_utilization" in abnormal_metrics and (
            "api_response_latency_ms" in abnormal_metrics or "api_p95_latency_ms" in abnormal_metrics
        ):
            possible_causes.append("CPU saturation may be causing request queuing and elevated API latency.")
            alternative_explanations.append("Downstream lock/I/O wait coinciding with background CPU load.")
        if "memory_utilization" in abnormal_metrics and has_service_failure:
            possible_causes.append("High memory pressure may be triggering GC pauses, swapping, or OOM degradation.")
            alternative_explanations.append("Host-level memory cache pressure unrelated to the service process.")
        if (
            {"disk_read_bytes_per_second", "disk_write_bytes_per_second"} & abnormal_metrics
            and ({"api_response_latency_ms", "api_p95_latency_ms"} & abnormal_metrics)
        ):
            possible_causes.append("Disk I/O saturation may be slowing database or storage-backed API responses.")
            alternative_explanations.append("Concurrent batch/OS backup activity.")
        if (
            {"network_receive_bytes_per_second", "network_transmit_bytes_per_second"} & abnormal_metrics
            and "service_availability" in abnormal_metrics
        ):
            possible_causes.append("Network throughput spike or saturation may be impacting service reachability.")
            alternative_explanations.append("Service process crash or port binding failure.")
        if has_drift and not has_service_failure:
            possible_causes.append("ADWIN detected a statistical distribution shift without observed service failure.")
            alternative_explanations.append("Normal workload pattern change rather than an infrastructure fault.")
        if has_service_failure and not has_drift:
            possible_causes.append("Service degradation occurred without an ADWIN concept-drift signal (acute fault).")
            alternative_explanations.append("Sudden dependency failure, bad request burst, or configuration error.")
        if not possible_causes:
            possible_causes.append("Observed metric threshold exceedance; correlated root cause is not yet established.")
            alternative_explanations.append("Localized resource contention or external workload change.")

        evidence_signals = len(abnormal_metrics) + (1 if has_drift else 0) + (1 if logs else 0)
        if evidence_signals >= 3 and missing_count == 0 and stale_count == 0:
            confidence = "moderate"
        elif evidence_signals >= 1:
            confidence = "low"
        else:
            confidence = "insufficient_evidence"

    timeline = [
        {
            "timestamp": _iso(obs.get("timestamp")),
            "type": "abnormal_metric",
            "metric_name": obs.get("metric_name"),
            "value": obs.get("metric_value"),
            "unit": obs.get("unit"),
            "scope": obs.get("scope", "unknown"),
        }
        for obs in abnormal_obs[:10]
    ] + [
        {
            "timestamp": _iso(d.get("timestamp")),
            "type": "adwin_drift",
            "metric_name": d.get("metric_name"),
            "previous_estimate": d.get("previous_estimate"),
            "current_estimate": d.get("current_estimate"),
            "unit": d.get("unit"),
        }
        for d in drift_events[:5]
    ]
    timeline.sort(key=lambda item: item.get("timestamp") or "")

    limitations = [
        "Observed facts are separated from inferred hypotheses; confidence is based on evidence completeness, not calibrated probability.",
        "ADWIN drift indicates distribution change, not confirmed infrastructure failure.",
    ]
    if missing_count:
        limitations.append(f"{missing_count} missing observation(s) were excluded without zero-filling.")
    if stale_count:
        limitations.append(f"{stale_count} stale/delayed observation(s) were excluded from causal correlation.")

    return {
        "affected_service": service,
        "earliest_abnormal_observation": (
            {
                "metric_name": earliest_abnormal.get("metric_name"),
                "value": earliest_abnormal.get("metric_value"),
                "unit": earliest_abnormal.get("unit"),
                "timestamp": _iso(earliest_abnormal.get("timestamp")),
            }
            if earliest_abnormal
            else None
        ),
        "contributing_factors": contributing_factors,
        "observed_facts": observed_facts,
        "possible_causes": possible_causes,
        "alternative_explanations": alternative_explanations,
        "timeline": timeline,
        "confidence": confidence,
        "limitations": limitations,
        "recommended_investigation": [
            "Inspect service logs and dependency health for the earliest abnormal timestamp.",
            "Verify whether ADWIN drift reflects expected workload changes before taking action.",
        ],
    }
