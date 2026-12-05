from datetime import datetime, timedelta, timezone

from backend.rca import correlate_and_investigate


def _obs(metric_name: str, value: float | None, unit: str, ts: datetime, status: str = "on_time"):
    return {
        "metric_name": metric_name,
        "metric_value": value,
        "unit": unit,
        "timestamp": ts,
        "scope": "service",
        "observation_status": status,
    }


def test_rca_high_cpu_with_increasing_api_latency() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="high_latency",
        evidence={},
        observations=[
            _obs("cpu_utilization", 92.0, "%", now - timedelta(seconds=20)),
            _obs("api_response_latency_ms", 1500.0, "ms", now - timedelta(seconds=10)),
        ],
        drift_events=[],
        logs=[],
    )
    assert result["affected_service"] == "order-api"
    assert result["earliest_abnormal_observation"]["metric_name"] == "cpu_utilization"
    assert any("CPU saturation" in c for c in result["possible_causes"])
    assert result["alternative_explanations"]


def test_rca_high_memory_with_service_degradation() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="api_failure",
        evidence={},
        observations=[
            _obs("memory_utilization", 95.0, "%", now - timedelta(seconds=20)),
            _obs("http_error_rate", 12.0, "%", now - timedelta(seconds=10)),
        ],
        drift_events=[],
        logs=[],
    )
    assert any("memory pressure" in c.lower() for c in result["possible_causes"])


def test_rca_disk_io_spike_with_increasing_response_time() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="high_latency",
        evidence={},
        observations=[
            _obs("disk_write_bytes_per_second", 80_000_000.0, "bytes/s", now - timedelta(seconds=15)),
            _obs("api_p95_latency_ms", 1800.0, "ms", now - timedelta(seconds=5)),
        ],
        drift_events=[],
        logs=[],
    )
    assert any("Disk I/O" in c for c in result["possible_causes"])


def test_rca_network_changes_with_api_availability_problems() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="correlated_telemetry",
        evidence={},
        observations=[
            _obs("network_receive_bytes_per_second", 70_000_000.0, "bytes/s", now - timedelta(seconds=15)),
            _obs("service_availability", 0.0, "ratio", now - timedelta(seconds=5)),
        ],
        drift_events=[],
        logs=[],
    )
    assert any("Network" in c for c in result["possible_causes"])


def test_rca_adwin_drift_without_service_failure() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="correlated_telemetry",
        evidence={},
        observations=[_obs("cpu_utilization", 40.0, "%", now)],
        drift_events=[{"metric_name": "cpu_utilization", "previous_estimate": 20.0, "current_estimate": 40.0, "unit": "%", "timestamp": now}],
        logs=[],
    )
    assert any("without observed service failure" in c for c in result["possible_causes"])


def test_rca_service_failure_without_adwin_signal() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="api_failure",
        evidence={},
        observations=[_obs("http_error_rate", 15.0, "%", now)],
        drift_events=[],
        logs=[{"event": "request_error", "status": 503}],
    )
    assert any("without an ADWIN concept-drift signal" in c for c in result["possible_causes"])


def test_rca_missing_and_stale_observations_return_insufficient_evidence() -> None:
    now = datetime.now(timezone.utc)
    result = correlate_and_investigate(
        service="order-api",
        kind="metric_anomaly",
        evidence={},
        observations=[
            _obs("cpu_utilization", None, "%", now, status="missing"),
            _obs("api_response_latency_ms", 2500.0, "ms", now - timedelta(minutes=10), status="delayed"),
        ],
        drift_events=[],
        logs=[],
    )
    assert result["confidence"] == "insufficient_evidence"
    assert any("missing" in l for l in result["limitations"])
    assert any("stale/delayed" in l for l in result["limitations"])
