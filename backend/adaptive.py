"""Shadow-only adaptive telemetry helpers; no live model is promoted here."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import expm1, isfinite, log1p
from threading import RLock
from typing import Any

from river.drift import ADWIN


MIN_BASELINE_SAMPLES = 20
MAX_DRIFT_STREAMS = 1000
BASELINE_WINDOW_SIZE = 100
EWMA_ALPHA = 0.2
VERIFIED_DATA_SOURCES = {"prometheus", "system", "application", "sentinel"}


@dataclass(frozen=True)
class DriftSignal:
    service_id: str
    host_id: str
    scope: str
    metric_name: str
    unit: str
    timestamp: datetime
    source: str
    previous_estimate: float
    current_estimate: float
    window_width: int


@dataclass
class _Stream:
    detector: ADWIN = field(default_factory=lambda: ADWIN(delta=0.002))
    last_timestamp: datetime | None = None


class AdaptiveDriftMonitor:
    """Observe valid, ordered values; ADWIN signals distribution drift only."""

    def __init__(self) -> None:
        self._streams: dict[tuple[str, str, str, str, str, str], _Stream] = {}
        self._lock = RLock()
        self._capacity_drops = 0

    @property
    def stream_count(self) -> int:
        with self._lock:
            return len(self._streams)

    @property
    def capacity_drops(self) -> int:
        with self._lock:
            return self._capacity_drops

    def observe(
        self,
        *,
        service_id: str,
        host_id: str,
        scope: str = "unknown",
        metric_name: str,
        unit: str,
        timestamp: datetime,
        value: float | None,
        source: str,
        valid: bool,
    ) -> DriftSignal | None:
        if not valid or value is None or not isfinite(value):
            return None
        if unit == "%" and not 0 <= value <= 100:
            return None
        if unit == "ratio" and not 0 <= value <= 1:
            return None
        if unit in {"ms", "requests/s", "bytes/s"} and value < 0:
            return None
        key = (service_id, host_id, scope, metric_name, unit, source)
        with self._lock:
            stream = self._streams.get(key)
            if stream is None:
                if len(self._streams) >= MAX_DRIFT_STREAMS:
                    self._capacity_drops += 1
                    return None
                stream = self._streams[key] = _Stream()
            if stream.last_timestamp is not None and timestamp <= stream.last_timestamp:
                return None

            if unit == "%":
                normalized_value = value / 100
                denormalize = lambda estimate: estimate * 100
            elif unit in {"ms", "requests/s", "bytes/s"}:
                normalized_value = log1p(value)
                denormalize = expm1
            else:
                normalized_value = value
                denormalize = lambda estimate: estimate
            previous_estimate = denormalize(float(stream.detector.estimation))
            stream.detector.update(normalized_value)
            stream.last_timestamp = timestamp
            if not stream.detector.drift_detected:
                return None
            return DriftSignal(
                service_id=service_id,
                host_id=host_id,
                scope=scope,
                metric_name=metric_name,
                unit=unit,
                timestamp=timestamp,
                source=source,
                previous_estimate=previous_estimate,
                current_estimate=denormalize(float(stream.detector.estimation)),
                window_width=int(stream.detector.width),
            )


def _compute_robust_stats(
    observations: list[dict[str, Any]],
    training_label: str,
) -> dict[str, Any] | None:
    observations.sort(key=lambda item: item["timestamp"])
    rolling = observations[-BASELINE_WINDOW_SIZE:]
    values = sorted(item["value"] for item in rolling)
    middle = len(values) // 2
    median = (
        values[middle]
        if len(values) % 2
        else (values[middle - 1] + values[middle]) / 2
    )
    deviations = sorted(abs(value - median) for value in values)
    middle = len(deviations) // 2
    mad = (
        deviations[middle]
        if len(deviations) % 2
        else (deviations[middle - 1] + deviations[middle]) / 2
    )
    ewma = rolling[0]["value"]
    for item in rolling[1:]:
        ewma = EWMA_ALPHA * item["value"] + (1 - EWMA_ALPHA) * ewma
    latest = rolling[-1]
    latest_timestamp = latest["timestamp"].astimezone(timezone.utc)
    age_seconds = max(0.0, (datetime.now(timezone.utc) - latest_timestamp).total_seconds())
    freshness_limit_seconds = max(60.0, latest["collection_interval_seconds"] * 2)
    if age_seconds > freshness_limit_seconds:
        return None
    sample_count = len(observations)
    confidence = (
        "high" if sample_count >= 100
        else "moderate" if sample_count >= 50
        else "low"
    )
    return {
        "service_id": observations[0].get("service_id", ""),
        "sample_count": sample_count,
        "rolling_window_size": len(rolling),
        "median": median,
        "median_absolute_deviation": mad,
        "ewma": ewma,
        "ewma_alpha": EWMA_ALPHA,
        "confidence": confidence,
        "scope": latest["scope"],
        "data_source": latest["data_source"],
        "workload_profile": latest["workload_profile"],
        "first_sample_at": observations[0]["timestamp"].astimezone(timezone.utc).isoformat(),
        "last_sample_at": latest_timestamp.isoformat(),
        "age_seconds": age_seconds,
        "freshness_limit_seconds": freshness_limit_seconds,
        "freshness": "fresh",
        "training_label": training_label,
    }


def build_normal_observation_profiles(
    observations_input: list[dict[str, Any]],
    minimum_samples: int = MIN_BASELINE_SAMPLES,
) -> tuple[dict[str, dict[str, Any]], list[int]]:
    """Summarize verified, on-time normal observations as inactive scoped profiles."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in observations_input:
        try:
            raw_value = item["value"]
            if raw_value is None:
                continue
            value = float(raw_value)
            obs_id = int(item["observation_id"])
            timestamp = item["timestamp"]
            data_source = str(item["data_source"])
            observation_status = str(item["observation_status"])
            scope = str(item.get("scope", "unknown"))
            workload_profile = str(item.get("workload_profile", "unclassified"))
            collection_interval_seconds = float(item["collection_interval_seconds"])
            if (
                not isfinite(value)
                or not isinstance(timestamp, datetime)
                or timestamp.tzinfo is None
                or timestamp.utcoffset() is None
                or timestamp > datetime.now(timezone.utc)
            ):
                continue
            if observation_status != "on_time" or data_source not in VERIFIED_DATA_SOURCES:
                continue
            if item.get("incident_confirmed", False) or item.get("advisory_anomaly", False) or item.get("synthetic", False):
                continue
            if not isfinite(collection_interval_seconds) or collection_interval_seconds <= 0:
                continue
            service_id = str(item["service_id"])
            host_id = str(item["host_id"])
            metric_name = str(item["metric_name"])
            unit = str(item["unit"])
            if unit == "%" and not 0 <= value <= 100:
                continue
            if unit == "ratio" and not 0 <= value <= 1:
                continue
            if unit in {"ms", "requests/s", "bytes/s"} and value < 0:
                continue
            key = "/".join(
                (service_id, host_id, scope, data_source, metric_name, unit, workload_profile)
            )
        except (KeyError, TypeError, ValueError):
            continue
        grouped.setdefault(key, []).append(
            {
                "value": value,
                "observation_id": obs_id,
                "timestamp": timestamp,
                "collection_interval_seconds": collection_interval_seconds,
                "scope": scope,
                "data_source": data_source,
                "workload_profile": workload_profile,
                "service_id": service_id,
            }
        )

    profiles: dict[str, dict[str, Any]] = {}
    used_ids: set[int] = set()
    for key, observations in grouped.items():
        if len(observations) < minimum_samples:
            continue
        profile = _compute_robust_stats(observations, training_label="verified_normal_observation")
        if profile is None:
            continue
        profiles[key] = profile
        used_ids.update(item["observation_id"] for item in observations)
    return profiles, sorted(used_ids)


def build_reviewed_nonincident_profiles(
    examples: list[dict[str, Any]],
    minimum_samples: int = MIN_BASELINE_SAMPLES,
) -> tuple[dict[str, dict[str, Any]], list[int]]:
    """Summarize only reviewed, valid observations as inactive scoped profiles."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for example in examples:
        try:
            value = float(example["value"])
            feedback_id = int(example["feedback_id"])
            timestamp = example["timestamp"]
            data_source = str(example["data_source"])
            observation_status = str(example["observation_status"])
            scope = str(example.get("scope", "unknown"))
            workload_profile = str(example.get("workload_profile", "unclassified"))
            collection_interval_seconds = float(example["collection_interval_seconds"])
            if (
                not isfinite(value)
                or not isinstance(timestamp, datetime)
                or timestamp.tzinfo is None
                or timestamp.utcoffset() is None
                or timestamp > datetime.now(timezone.utc)
            ):
                continue
            if example["classification"] != "false_positive":
                continue
            if observation_status != "on_time" or data_source not in VERIFIED_DATA_SOURCES:
                continue
            if example.get("incident_confirmed", False) or example.get("synthetic", False):
                continue
            if not isfinite(collection_interval_seconds) or collection_interval_seconds <= 0:
                continue
            service_id = str(example["service_id"])
            host_id = str(example["host_id"])
            metric_name = str(example["metric_name"])
            unit = str(example["unit"])
            key = "/".join(
                (service_id, host_id, scope, data_source, metric_name, unit, workload_profile)
            )
        except (KeyError, TypeError, ValueError):
            continue
        grouped.setdefault(key, []).append(
            {
                "value": value,
                "feedback_id": feedback_id,
                "timestamp": timestamp,
                "collection_interval_seconds": collection_interval_seconds,
                "scope": scope,
                "data_source": data_source,
                "workload_profile": workload_profile,
                "service_id": service_id,
            }
        )

    profiles: dict[str, dict[str, Any]] = {}
    feedback_ids: set[int] = set()
    for key, observations in grouped.items():
        if len(observations) < minimum_samples:
            continue
        observations.sort(key=lambda item: item["timestamp"])
        rolling = observations[-BASELINE_WINDOW_SIZE:]
        values = sorted(item["value"] for item in rolling)
        middle = len(values) // 2
        median = (
            values[middle]
            if len(values) % 2
            else (values[middle - 1] + values[middle]) / 2
        )
        deviations = sorted(abs(value - median) for value in values)
        middle = len(deviations) // 2
        mad = (
            deviations[middle]
            if len(deviations) % 2
            else (deviations[middle - 1] + deviations[middle]) / 2
        )
        ewma = rolling[0]["value"]
        for item in rolling[1:]:
            ewma = EWMA_ALPHA * item["value"] + (1 - EWMA_ALPHA) * ewma
        latest = rolling[-1]
        latest_timestamp = latest["timestamp"].astimezone(timezone.utc)
        age_seconds = max(0.0, (datetime.now(timezone.utc) - latest_timestamp).total_seconds())
        freshness_limit_seconds = max(60.0, latest["collection_interval_seconds"] * 2)
        if age_seconds > freshness_limit_seconds:
            continue
        profiles[key] = {
            "service_id": observations[0].get("service_id", key.split("/")[0]),
            "sample_count": len(observations),
            "rolling_window_size": len(rolling),
            "median": median,
            "median_absolute_deviation": mad,
            "ewma": ewma,
            "ewma_alpha": EWMA_ALPHA,
            "scope": latest["scope"],
            "data_source": latest["data_source"],
            "workload_profile": latest["workload_profile"],
            "first_sample_at": observations[0]["timestamp"].astimezone(timezone.utc).isoformat(),
            "last_sample_at": latest_timestamp.isoformat(),
            "age_seconds": age_seconds,
            "freshness_limit_seconds": freshness_limit_seconds,
            "freshness": "fresh" if age_seconds <= freshness_limit_seconds else "stale",
            "training_label": "human_reviewed_false_positive",
        }
        feedback_ids.update(item["feedback_id"] for item in observations)
    return profiles, sorted(feedback_ids)
