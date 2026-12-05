from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend import order_api
from backend import system_exporter
from backend.telemetry_adapters import parse_prometheus_query_results, query_prometheus_observations


def test_order_api_exports_real_counters_and_histogram_types() -> None:
    client = TestClient(order_api.app)
    assert client.get("/api/orders").status_code == 200
    exposition = client.get("/metrics").text
    assert "# TYPE sentinel_http_requests_total counter" in exposition
    assert "# TYPE sentinel_http_request_duration_seconds histogram" in exposition
    assert 'route="/api/orders"' in exposition
    assert '_count{host_id="' in exposition


def test_order_api_reports_request_metrics_missing_before_first_request(monkeypatch) -> None:
    monkeypatch.setattr(order_api, "_requests", deque(maxlen=2000))
    client = TestClient(order_api.app)

    response = client.get("/api/metrics")

    assert response.status_code == 200
    assert response.json()["api_latency_ms"] is None
    assert response.json()["error_rate"] is None
    assert response.json()["request_rate"] is None


def test_system_exporter_accepts_windows_paths_and_reports_runtime_scope(monkeypatch) -> None:
    observed_paths: list[str] = []
    monkeypatch.setattr(system_exporter, "METRICS_SCOPE", "host")

    def disk_usage(path: str) -> SimpleNamespace:
        observed_paths.append(path)
        return SimpleNamespace(percent=42.0)

    monkeypatch.setattr(system_exporter.psutil, "cpu_percent", lambda interval=None: 12.5)
    monkeypatch.setattr(system_exporter.psutil, "virtual_memory", lambda: SimpleNamespace(percent=54.0))
    monkeypatch.setattr(system_exporter.psutil, "disk_usage", disk_usage)
    monkeypatch.setattr(system_exporter.psutil, "disk_io_counters", lambda: None)
    monkeypatch.setattr(system_exporter.psutil, "net_io_counters", lambda: None)

    client = TestClient(system_exporter.app)
    health = client.get("/health")
    response = client.get("/metrics")

    assert health.status_code == 200
    assert health.json() == {"status": "ok", "scope": "host"}
    assert response.status_code == 200
    assert observed_paths and all(isinstance(path, str) for path in observed_paths)
    assert "sentinel_host_cpu_utilization_percent" in response.text
    assert "sentinel_host_memory_utilization_percent" in response.text
    assert "sentinel_host_disk_utilization_percent" in response.text


def test_prometheus_query_results_preserve_labels_units_and_server_timestamps() -> None:
    timestamp = datetime.now(timezone.utc).timestamp()
    records = parse_prometheus_query_results(
        {
            "cpu_utilization": [
                {
                    "metric": {"service_id": "node-a", "host_id": "host-a", "scope": "host"},
                    "value": [timestamp, "42.5"],
                    "sample_timestamp_seconds": timestamp - 5,
                }
            ],
            "request_rate": [
                {
                    "metric": {"service_id": "order-api", "host_id": "host-a", "scope": "service"},
                    "value": [timestamp, "1.25"],
                }
            ],
        },
        30,
    )
    assert len(records) == 2
    assert records[0]["metric_name"] == "cpu_utilization"
    assert records[0]["unit"] == "%"
    assert records[0]["data_source"] == "prometheus"
    assert records[0]["timestamp"].tzinfo == timezone.utc
    assert records[0]["timestamp"].timestamp() == timestamp - 5
    assert records[0]["scope"] == "host"
    assert records[1]["unit"] == "requests/s"
    assert records[1]["scope"] == "service"


def test_prometheus_query_parser_does_not_invent_missing_data_and_rejects_nonfinite_values() -> None:
    timestamp = datetime.now(timezone.utc).timestamp()
    absent = parse_prometheus_query_results({"cpu_utilization": []}, 30)
    assert absent == []

    import pytest

    with pytest.raises(ValueError, match="non-finite"):
        parse_prometheus_query_results(
            {
                "cpu_utilization": [
                    {
                        "metric": {"service_id": "sentinel-host", "host_id": "host-a", "scope": "host"},
                        "value": [timestamp, "NaN"],
                    }
                ]
            },
            30,
        )


def test_prometheus_client_uses_only_fixed_queries(monkeypatch) -> None:
    observed_queries: list[str] = []

    class FakeResponse:
        def __init__(self, value: str, include_metric_name: bool):
            self.value = value
            self.include_metric_name = include_metric_name

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            labels = {"service_id": "orders", "host_id": "node-a", "scope": "service"}
            if self.include_metric_name:
                labels["__name__"] = "test_metric"
            return {
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": labels,
                            "value": [datetime.now(timezone.utc).timestamp(), self.value],
                        }
                    ],
                },
            }

    class FakeClient:
        def __init__(self, timeout: float):
            assert timeout == 5

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url: str, params: dict[str, str]) -> FakeResponse:
            assert url == "http://prometheus:9090/api/v1/query"
            observed_queries.append(params["query"])
            is_timestamp_query = params["query"].startswith("timestamp(")
            return FakeResponse(
                str(datetime.now(timezone.utc).timestamp())
                if is_timestamp_query else "1",
                not is_timestamp_query,
            )

    monkeypatch.setattr("backend.telemetry_adapters.httpx.Client", FakeClient)
    records = query_prometheus_observations("http://prometheus:9090/", 30)
    assert len(records) == 13
    assert len(observed_queries) == 26
    assert any(query.startswith("rate(") for query in observed_queries)
    assert any(query.startswith("timestamp(rate(") for query in observed_queries)
    assert any("histogram" not in query and "_seconds_sum" in query for query in observed_queries)
    assert all("service_id" in record and "host_id" in record for record in records)
    assert all(record["scope"] == "service" for record in records)
