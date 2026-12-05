"""Adapters that normalize host, application, and Prometheus samples."""

import os
import socket
import time
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from threading import Lock
from typing import Any

import httpx
import psutil
from prometheus_client.parser import text_string_to_metric_families


_RUNTIME_SCOPE = "host" if os.name == "nt" else "container"
_VALID_SCOPES = {"host", "container", "service"}


class SystemTelemetryAdapter:
    def __init__(self) -> None:
        self._previous_disk: Any = None
        self._previous_network: Any = None
        self._previous_monotonic: float | None = None
        self._lock = Lock()

    def collect(
        self,
        service_id: str = "sentinel-host",
        host_id: str | None = None,
        collection_interval_seconds: float = 10,
    ) -> list[dict[str, Any]]:
        with self._lock:
            return self._collect(service_id, host_id, collection_interval_seconds)

    def _collect(
        self,
        service_id: str,
        host_id: str | None,
        collection_interval_seconds: float,
    ) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        monotonic = time.monotonic()
        current_disk = psutil.disk_io_counters()
        current_network = psutil.net_io_counters()
        elapsed = monotonic - self._previous_monotonic if self._previous_monotonic is not None else None

        def rate(current: int, previous: int | None) -> float | None:
            if previous is None or elapsed is None or elapsed <= 0:
                return None
            delta = current - previous
            return delta / elapsed if delta >= 0 else None

        values: dict[str, float | None] = {
            "cpu_utilization": psutil.cpu_percent(interval=None),
            "memory_utilization": psutil.virtual_memory().percent,
            "disk_utilization": psutil.disk_usage(Path.home().anchor or "/").percent,
            "disk_read_bytes_per_second": (
                rate(current_disk.read_bytes, self._previous_disk.read_bytes)
                if current_disk is not None and self._previous_disk is not None
                else None
            ),
            "disk_write_bytes_per_second": (
                rate(current_disk.write_bytes, self._previous_disk.write_bytes)
                if current_disk is not None and self._previous_disk is not None
                else None
            ),
            "network_receive_bytes_per_second": (
                rate(current_network.bytes_recv, self._previous_network.bytes_recv)
                if current_network is not None and self._previous_network is not None
                else None
            ),
            "network_transmit_bytes_per_second": (
                rate(current_network.bytes_sent, self._previous_network.bytes_sent)
                if current_network is not None and self._previous_network is not None
                else None
            ),
        }
        self._previous_disk = current_disk
        self._previous_network = current_network
        self._previous_monotonic = monotonic
        host = host_id or socket.gethostname()
        return [
            {
                "service_id": service_id,
                "host_id": host,
                "scope": _RUNTIME_SCOPE,
                "metric_name": name,
                "metric_value": value,
                "unit": _METRIC_UNITS[name],
                "timestamp": now,
                "data_source": "system",
                "collection_interval_seconds": collection_interval_seconds,
            }
            for name, value in values.items()
        ]


_METRIC_UNITS = {
    "cpu_utilization": "%",
    "memory_utilization": "%",
    "disk_utilization": "%",
    "disk_read_bytes_per_second": "bytes/s",
    "disk_write_bytes_per_second": "bytes/s",
    "network_receive_bytes_per_second": "bytes/s",
    "network_transmit_bytes_per_second": "bytes/s",
    "api_response_latency_ms": "ms",
    "api_p95_latency_ms": "ms",
    "http_4xx_rate": "%",
    "http_error_rate": "%",
    "request_rate": "requests/s",
    "service_availability": "ratio",
}

_PROMETHEUS_METRICS = {
    "sentinel_cpu_utilization_percent": ("cpu_utilization", "%"),
    "sentinel_memory_utilization_percent": ("memory_utilization", "%"),
    "sentinel_disk_utilization_percent": ("disk_utilization", "%"),
    "sentinel_disk_read_bytes_per_second": ("disk_read_bytes_per_second", "bytes/s"),
    "sentinel_disk_write_bytes_per_second": ("disk_write_bytes_per_second", "bytes/s"),
    "sentinel_network_receive_bytes_per_second": ("network_receive_bytes_per_second", "bytes/s"),
    "sentinel_network_transmit_bytes_per_second": ("network_transmit_bytes_per_second", "bytes/s"),
    "sentinel_api_latency_ms": ("api_response_latency_ms", "ms"),
    "sentinel_api_p95_latency_ms": ("api_p95_latency_ms", "ms"),
    "sentinel_http_4xx_rate_percent": ("http_4xx_rate", "%"),
    "sentinel_http_5xx_rate_percent": ("http_error_rate", "%"),
    "sentinel_request_rate_per_second": ("request_rate", "requests/s"),
    "sentinel_service_availability_ratio": ("service_availability", "ratio"),
}

_PROMETHEUS_QUERIES = {
    "cpu_utilization": ("sentinel_host_cpu_utilization_percent", "%"),
    "memory_utilization": ("sentinel_host_memory_utilization_percent", "%"),
    "disk_utilization": ("sentinel_host_disk_utilization_percent", "%"),
    "disk_read_bytes_per_second": ("rate(sentinel_host_disk_read_bytes_total[2m])", "bytes/s"),
    "disk_write_bytes_per_second": ("rate(sentinel_host_disk_write_bytes_total[2m])", "bytes/s"),
    "network_receive_bytes_per_second": ("rate(sentinel_host_network_receive_bytes_total[2m])", "bytes/s"),
    "network_transmit_bytes_per_second": ("rate(sentinel_host_network_transmit_bytes_total[2m])", "bytes/s"),
    "request_rate": (
        "sum by (service_id, host_id, scope) (rate(sentinel_http_requests_total[2m]))",
        "requests/s",
    ),
    "api_response_latency_ms": (
        "1000 * sum by (service_id, host_id, scope) (rate(sentinel_http_request_duration_seconds_sum[2m])) "
        "/ sum by (service_id, host_id, scope) (rate(sentinel_http_request_duration_seconds_count[2m]))",
        "ms",
    ),
    "api_p95_latency_ms": (
        "1000 * histogram_quantile(0.95, sum by (service_id, host_id, scope, le) (rate(sentinel_http_request_duration_seconds_bucket[2m]))) "
        "and on (service_id, host_id, scope) (sum by (service_id, host_id, scope) (rate(sentinel_http_request_duration_seconds_count[2m])) > 0)",
        "ms",
    ),
    "http_4xx_rate": (
        "100 * sum by (service_id, host_id, scope) (rate(sentinel_http_requests_total{status_code=~\"4..\"}[2m])) "
        "/ clamp_min(sum by (service_id, host_id, scope) (rate(sentinel_http_requests_total[2m])), 1e-12)",
        "%",
    ),
    "http_error_rate": (
        "100 * sum by (service_id, host_id, scope) (rate(sentinel_http_requests_total{status_code=~\"5..\"}[2m])) "
        "/ clamp_min(sum by (service_id, host_id, scope) (rate(sentinel_http_requests_total[2m])), 1e-12)",
        "%",
    ),
    "service_availability": (
        'label_replace(up{job="order-api"}, "scope", "service", "job", ".*")',
        "ratio",
    ),
}


def parse_prometheus_query_results(
    results: dict[str, list[dict[str, Any]]],
    collection_interval_seconds: float,
) -> list[dict[str, Any]]:
    """Convert fixed Prometheus query vectors into normalized observations."""
    observations: list[dict[str, Any]] = []
    for metric_name, series in results.items():
        unit = _PROMETHEUS_QUERIES.get(metric_name)
        if unit is None:
            raise ValueError(f"Unsupported Prometheus query metric: {metric_name}")
        for item in series:
            labels = item.get("metric", {})
            service_id = labels.get("service_id")
            host_id = labels.get("host_id")
            scope = labels.get("scope", "unknown")
            value = item.get("value")
            if not service_id or not host_id or not isinstance(value, (list, tuple)) or len(value) != 2:
                continue
            sample_timestamp_seconds = float(
                item.get("sample_timestamp_seconds", value[0])
            )
            metric_value = float(value[1])
            if not isfinite(sample_timestamp_seconds) or not isfinite(metric_value):
                raise ValueError(f"Prometheus returned a non-finite value for {metric_name}")
            timestamp = datetime.fromtimestamp(sample_timestamp_seconds, timezone.utc)
            observations.append(
                {
                    "service_id": service_id,
                    "host_id": host_id,
                    "scope": scope if scope in _VALID_SCOPES else "unknown",
                    "metric_name": metric_name,
                    "metric_value": metric_value,
                    "unit": unit[1],
                    "timestamp": timestamp,
                    "data_source": "prometheus",
                    "collection_interval_seconds": collection_interval_seconds,
                }
            )
    return observations


def query_prometheus_observations(
    prometheus_url: str,
    collection_interval_seconds: float,
    timeout_seconds: float = 5,
) -> list[dict[str, Any]]:
    """Query only predeclared PromQL expressions; never interpolate caller input."""
    base_url = prometheus_url.rstrip("/")
    results: dict[str, list[dict[str, Any]]] = {}

    def label_identity(item: dict[str, Any]) -> tuple[tuple[str, str], ...]:
        return tuple(
            sorted(
                (key, value)
                for key, value in item.get("metric", {}).items()
                if key != "__name__"
            )
        )

    with httpx.Client(timeout=timeout_seconds) as client:
        for metric_name, (query, _) in _PROMETHEUS_QUERIES.items():
            response = client.get(f"{base_url}/api/v1/query", params={"query": query})
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") != "success" or payload.get("data", {}).get("resultType") != "vector":
                raise ValueError(f"Prometheus returned an invalid instant-query response for {metric_name}")
            query_results = payload["data"]["result"]
            timestamp_response = client.get(
                f"{base_url}/api/v1/query",
                params={"query": f"timestamp({query})"},
            )
            timestamp_response.raise_for_status()
            timestamp_payload = timestamp_response.json()
            if (
                timestamp_payload.get("status") != "success"
                or timestamp_payload.get("data", {}).get("resultType") != "vector"
            ):
                raise ValueError(
                    f"Prometheus returned an invalid sample-timestamp response for {metric_name}"
                )
            timestamps_by_labels = {
                label_identity(item): item.get("value")
                for item in timestamp_payload["data"]["result"]
            }
            timestamped_results = []
            for item in query_results:
                timestamp_value = timestamps_by_labels.get(label_identity(item))
                if isinstance(timestamp_value, (list, tuple)) and len(timestamp_value) == 2:
                    item["sample_timestamp_seconds"] = timestamp_value[1]
                    timestamped_results.append(item)
            results[metric_name] = timestamped_results
    return parse_prometheus_query_results(results, collection_interval_seconds)


def query_prometheus_targets(
    prometheus_url: str,
    timeout_seconds: float = 5,
) -> list[dict[str, Any]]:
    """Return sanitized scrape health for the configured Sentinel demo jobs."""
    expected_jobs = {"sentinel-control-api", "order-api", "sentinel-system-exporter"}
    response = httpx.get(
        f"{prometheus_url.rstrip('/')}/api/v1/targets",
        params={"state": "active"},
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") != "success":
        raise ValueError("Prometheus returned an invalid target-status response")
    targets = payload.get("data", {}).get("activeTargets")
    if not isinstance(targets, list):
        raise ValueError("Prometheus target-status response has no active target list")
    result = []
    for target in targets:
        labels = target.get("labels", {})
        job = labels.get("job")
        if job not in expected_jobs:
            continue
        last_scrape = target.get("lastScrape")
        try:
            last_scrape_at = (
                datetime.fromisoformat(last_scrape.replace("Z", "+00:00")).astimezone(timezone.utc)
                if isinstance(last_scrape, str) and last_scrape
                else None
            )
        except ValueError:
            last_scrape_at = None
        result.append(
            {
                "job": job,
                "instance": target.get("scrapeUrl"),
                "health": target.get("health", "unknown"),
                "last_scrape_at": last_scrape_at,
                "has_error": bool(target.get("lastError")),
            }
        )
    return sorted(result, key=lambda item: item["job"])


def parse_prometheus_text(
    content: str,
    collection_interval_seconds: float,
    default_timestamp: datetime | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Only import explicitly mapped Sentinel metrics with service/host labels."""
    observations: list[dict[str, Any]] = []
    ignored = 0
    fallback_time = default_timestamp or datetime.now(timezone.utc)
    for family in text_string_to_metric_families(content):
        for sample in family.samples:
            mapped = _PROMETHEUS_METRICS.get(sample.name)
            if mapped is None:
                ignored += 1
                continue
            service_id = sample.labels.get("service_id")
            host_id = sample.labels.get("host_id")
            if not service_id or not host_id:
                ignored += 1
                continue
            sample_value = float(sample.value)
            timestamp_seconds = float(sample.timestamp) if sample.timestamp is not None else None
            if not isfinite(sample_value) or (timestamp_seconds is not None and not isfinite(timestamp_seconds)):
                ignored += 1
                continue
            sample_time = datetime.fromtimestamp(timestamp_seconds, timezone.utc) if timestamp_seconds is not None else fallback_time
            metric_name, unit = mapped
            observations.append(
                {
                    "service_id": service_id,
                    "host_id": host_id,
                    "scope": (
                        sample.labels.get("scope")
                        if sample.labels.get("scope") in _VALID_SCOPES
                        else "unknown"
                    ),
                    "metric_name": metric_name,
                    "metric_value": sample_value,
                    "unit": unit,
                    "timestamp": sample_time,
                    "data_source": "prometheus",
                    "collection_interval_seconds": collection_interval_seconds,
                }
            )
    return observations, ignored


def application_observations(
    metrics: dict[str, Any],
    health: dict[str, Any],
    service_id: str,
    host_id: str,
    collection_interval_seconds: float,
    observed_at: datetime | None = None,
) -> list[dict[str, Any]]:
    timestamp = observed_at or datetime.now(timezone.utc)
    mapping = {
        "api_latency_ms": ("api_response_latency_ms", "ms"),
        "error_rate": ("http_error_rate", "%"),
        "request_rate": ("request_rate", "requests/s"),
    }
    observations = []
    for source_name, (metric_name, unit) in mapping.items():
        value = metrics.get(source_name)
        observations.append(
            {
                "service_id": service_id,
                "host_id": host_id,
                "scope": "service",
                "metric_name": metric_name,
                "metric_value": value,
                "unit": unit,
                "timestamp": timestamp,
                "data_source": "application",
                "collection_interval_seconds": collection_interval_seconds,
            }
        )
    status = health.get("status")
    observations.append(
        {
            "service_id": service_id,
            "host_id": host_id,
            "scope": "service",
            "metric_name": "service_availability",
            "metric_value": (
                1.0 if status in {"healthy", "ok"}
                else 0.0 if status in {"unavailable", "unhealthy"}
                else None
            ),
            "unit": "ratio",
            "timestamp": timestamp,
            "data_source": "application",
            "collection_interval_seconds": collection_interval_seconds,
        }
    )
    return observations
