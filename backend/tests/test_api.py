from collections.abc import Generator
from datetime import timedelta
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend import main
from backend.adaptive import AdaptiveDriftMonitor
from backend.auth import Principal, require_roles
from backend.anomaly import AnomalyDetector
from backend.database import Base, get_session
from backend.models import (
    AdaptiveBaselineVersion,
    AdaptiveDriftEvent,
    AuditEvent,
    Incident,
    IncidentFeedback,
    MetricSample,
    MLPrediction,
    ShadowPrediction,
    TelemetryObservation,
)


@pytest.fixture
def api(tmp_path, monkeypatch) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    test_engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(test_engine)
    testing_sessions = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    def override_session():
        with testing_sessions() as session:
            yield session

    main.app.dependency_overrides[get_session] = override_session
    monkeypatch.setattr(main, "adaptive_drift_monitor", AdaptiveDriftMonitor())
    test_principal = Principal("test-oncall", frozenset({"administrator"}))
    for role in ("viewer", "operator", "administrator"):
        main.app.dependency_overrides[require_roles(role)] = lambda principal=test_principal: principal
    monkeypatch.setattr(main, "detector", AnomalyDetector())
    monkeypatch.setattr(main, "LOCAL_TEST_MODE", False)
    monkeypatch.setenv("SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS", "0")
    with TestClient(main.app) as client:
        yield client, testing_sessions
    main.app.dependency_overrides.clear()
    test_engine.dispose()


def create_incident(sessions: sessionmaker[Session], service: str = "order-api") -> int:
    with sessions() as session:
        incident = Incident(
            service=service,
            severity="warning",
            status="active",
            kind="api_failure",
            summary="Observed test incident",
            evidence={"cpu_percent": 25, "memory_percent": 40, "api_latency_ms": 100, "error_rate": 0},
        )
        session.add(incident)
        session.commit()
        return incident.id


def test_health_and_metric_sample_are_real_persisted_records(api, monkeypatch) -> None:
    client, sessions = api

    class ProbeResponse:
        status_code = 200

    class ProbeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            assert url.endswith("/api/orders")
            time.sleep(1.01)
            return ProbeResponse()

    def observed_http(url: str, timeout: float = 2.0):
        if url.endswith("/metrics"):
            return {
                "cpu_percent": 18,
                "memory_percent": 44,
                "api_latency_ms": 115,
                "error_rate": 0,
                "request_rate": 0.2,
                "active_connections": 1,
            }
        if url.endswith("/health"):
            return {"status": "healthy", "database": "healthy"}
        raise AssertionError(f"Unexpected probe URL: {url}")

    monkeypatch.setattr(main.httpx, "Client", ProbeClient)
    monkeypatch.setattr(main, "_http_json", observed_http)
    monkeypatch.setattr(main, "_container_observations", lambda: (None, None, None))
    monkeypatch.setattr(main.psutil, "cpu_percent", lambda interval=None: 20)
    monkeypatch.setattr(main.psutil, "virtual_memory", lambda: SimpleNamespace(percent=95))

    assert client.get("/api/health").json()["service"] == "sentinel-control-api"
    response = client.get("/api/metrics/current")
    assert response.status_code == 200
    data = response.json()
    assert data["api_latency_ms"] >= 1000
    assert data["cpu_percent"] == 20
    assert data["memory_percent"] == 95
    assert data["probe_status_code"] == 200
    assert data["probe_latency_ms"] >= 0
    assert data["telemetry_scope"] == "host-fallback"
    assert data["detector_status"] == "insufficient_data"
    assert data["anomaly"] is True
    assert data["anomaly_score"] is None
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(MetricSample)) == 1
        anomaly = session.scalar(select(Incident).where(Incident.kind == "metric_anomaly"))
        assert anomaly is not None
        assert anomaly.service == "host"


def test_adaptive_status_reports_missing_and_stale_series_without_zero_filling(api, monkeypatch) -> None:
    client, sessions = api
    monkeypatch.setattr(main, "PROMETHEUS_URL", "")
    now = main.utc_now()
    with sessions() as session:
        session.add_all(
            [
                TelemetryObservation(
                    service_id="sentinel-host",
                    host_id="host-a",
                    scope="host",
                    metric_name="memory_utilization",
                    metric_value=None,
                    unit="%",
                    timestamp=now,
                    data_source="prometheus",
                    collection_interval_seconds=30,
                    observation_status="missing",
                ),
                TelemetryObservation(
                    service_id="orders",
                    host_id="host-a",
                    scope="service",
                    metric_name="request_rate",
                    metric_value=2.0,
                    unit="requests/s",
                    timestamp=now - timedelta(minutes=10),
                    data_source="prometheus",
                    collection_interval_seconds=30,
                    observation_status="on_time",
                ),
            ]
        )
        session.commit()

    response = client.get("/api/adaptive/status")

    assert response.status_code == 200
    quality = response.json()["telemetry_quality"]
    assert quality["missing_values_are_not_zero"] is True
    assert quality["collection"]["configured"] is False
    missing = next(item for item in quality["series"] if item["metric_name"] == "memory_utilization")
    stale = next(item for item in quality["series"] if item["metric_name"] == "request_rate")
    assert missing["valued_samples"] == 0
    assert missing["freshness"] == "unavailable"
    assert stale["freshness"] == "stale"
    assert missing["scope"] == "host"
    assert stale["scope"] == "service"


@pytest.mark.parametrize(
    "order_metrics",
    [
        None,
        {"api_latency_ms": 0, "error_rate": 0, "request_rate": 0, "active_connections": 0},
    ],
)
def test_missing_order_api_metrics_remain_unavailable_in_dashboard(api, monkeypatch, order_metrics) -> None:
    client, sessions = api

    class ProbeResponse:
        status_code = 200

    class ProbeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            assert url.endswith("/api/orders")
            return ProbeResponse()

    def unavailable_http(url: str, timeout: float = 2.0):
        if url.endswith("/api/metrics"):
            if order_metrics is None:
                raise OSError("Order API metrics are unavailable")
            return order_metrics
        if url.endswith("/health"):
            return {"status": "healthy", "database": "healthy"}
        raise AssertionError(f"Unexpected probe URL: {url}")

    monkeypatch.setattr(main.httpx, "Client", ProbeClient)
    monkeypatch.setattr(main, "_http_json", unavailable_http)
    monkeypatch.setattr(main, "_container_observations", lambda: (None, None, None))
    monkeypatch.setattr(main.psutil, "cpu_percent", lambda interval=None: 23)
    monkeypatch.setattr(main.psutil, "virtual_memory", lambda: SimpleNamespace(percent=47))

    response = client.get("/api/metrics/current")
    assert response.status_code == 200
    data = response.json()
    assert data["cpu_percent"] == 23
    assert data["memory_percent"] == 47
    assert data["order_api_metrics_available"] is False
    assert data["api_latency_ms"] is None
    assert data["error_rate"] is None
    assert data["request_rate"] is None
    assert data["anomaly_score"] is None
    assert data["detector_status"] == "insufficient_data"

    with sessions() as session:
        sample = session.scalar(select(MetricSample))
        assert sample is not None
        assert sample.order_metrics_available is False


def test_adaptive_routes_report_unavailable_until_human_review(api) -> None:
    client, sessions = api
    status = client.get("/api/adaptive/status").json()
    assert status["mode"] == "shadow_only"
    assert status["adaptive_baseline"]["status"] == "insufficient_validated_labels"
    assert status["adaptive_random_forest"]["training_enabled"] is False
    assert status["risk_prediction"]["status"] == "unavailable"
    assert status["current_detector"]["operational_decisions_unchanged"] is True

    response = client.post("/api/adaptive/baselines/candidates")
    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_validated_labels"
    assert response.json()["candidate_created"] is False
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(AdaptiveBaselineVersion)) == 0


def test_operator_can_create_unvalidated_baseline_from_reviewed_false_positives(api) -> None:
    client, sessions = api
    now = main.utc_now()
    with sessions() as session:
        for index in range(20):
            observation = TelemetryObservation(
                service_id="orders",
                host_id="host-a",
                scope="host",
                metric_name="cpu_utilization",
                metric_value=float(index),
                unit="%",
                timestamp=now - timedelta(seconds=20 - index),
                data_source="prometheus",
                collection_interval_seconds=30,
                observation_status="on_time",
            )
            session.add(observation)
            session.flush()
            prediction = ShadowPrediction(
                observation_id=observation.id,
                detector_name="test-detector",
                model_version="test-v1",
                detector_decision="advisory_anomaly",
                anomaly_score=0.5,
                explanation="Reviewed example",
                source_data={"value": float(index)},
            )
            session.add(prediction)
            session.flush()
            session.add(
                IncidentFeedback(
                    prediction_id=prediction.id,
                    classification="false_positive",
                    incident_reference=f"review-{index}",
                    supporting_evidence={"reviewed": True},
                    original_prediction={"decision": "advisory_anomaly"},
                    idempotency_key=f"adaptive-review-{index:04d}",
                )
            )
        session.commit()

    response = client.post("/api/adaptive/baselines/candidates")
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "unvalidated_candidate"
    assert result["activated"] is False
    assert result["sample_count"] == 20
    profile = result["profiles"][
        "orders/host-a/host/prometheus/cpu_utilization/%/unclassified"
    ]
    assert profile["median"] == 9.5
    assert profile["training_label"] == "human_reviewed_false_positive"
    assert profile["scope"] == "host"
    assert profile["freshness"] in {"fresh", "stale"}
    with sessions() as session:
        saved = session.scalar(select(AdaptiveBaselineVersion))
        audit = session.scalar(
            select(AuditEvent).where(AuditEvent.action == "adaptive_baseline_candidate_created")
        )
        assert saved is not None
        assert saved.status == "unvalidated_candidate"
        assert audit is not None
        assert audit.details["activated"] is False


def test_adwin_drift_signal_is_persisted_with_audit_event(api, monkeypatch) -> None:
    from backend.adaptive import DriftSignal

    client, sessions = api
    timestamp = main.utc_now()

    class SignalOnce:
        def observe(self, **kwargs):
            return DriftSignal(
                service_id=kwargs["service_id"],
                host_id=kwargs["host_id"],
                scope=kwargs["scope"],
                metric_name=kwargs["metric_name"],
                unit=kwargs["unit"],
                timestamp=kwargs["timestamp"],
                source=kwargs["source"],
                previous_estimate=10,
                current_estimate=70,
                window_width=32,
            )

    monkeypatch.setattr(main, "adaptive_drift_monitor", SignalOnce())
    response = client.post(
        "/api/telemetry/observations",
        headers={"Authorization": "Bearer test"},
        json={
            "observations": [
                {
                    "service_id": "orders",
                    "host_id": "host-a",
                    "metric_name": "cpu_utilization",
                    "metric_value": 70,
                    "unit": "%",
                    "timestamp": timestamp.isoformat(),
                    "data_source": "manual",
                    "collection_interval_seconds": 10,
                }
            ]
        },
    )
    assert response.status_code == 200
    with sessions() as session:
        event = session.scalar(select(AdaptiveDriftEvent))
        audit = session.scalar(
            select(AuditEvent).where(AuditEvent.action == "adaptive_drift_detected")
        )
        assert event is not None
        assert event.detector_name == "River ADWIN"
        assert event.previous_estimate == 10
        assert event.current_estimate == 70
        assert audit is not None
        assert audit.details["automatic_retraining"] is False


def test_log_endpoint_reports_upstream_failure_instead_of_empty_success(api, monkeypatch) -> None:
    from urllib.error import URLError

    client, _ = api

    def unavailable_logs(url: str, timeout: float = 2.0):
        raise URLError("unavailable")

    monkeypatch.setattr(main, "_http_json", unavailable_logs)
    response = client.get("/api/logs")
    assert response.status_code == 502
    assert "logs are unavailable" in response.json()["detail"]


def test_rejection_is_audited_and_does_not_execute_recovery(api) -> None:
    client, sessions = api
    incident_id = create_incident(sessions)

    response = client.post(
        f"/api/incidents/{incident_id}/reject",
        json={"rejected_by": "on-call", "reason": "Inspect API logs before any restart."},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["executed_action"] is None
    with sessions() as session:
        event = session.scalar(select(AuditEvent).where(AuditEvent.action == "recovery_rejected"))
        assert event is not None
        assert event.actor == "test-oncall"


def test_recovery_and_simulation_are_disabled_outside_local_profile(api) -> None:
    client, sessions = api
    incident_id = create_incident(sessions)

    recovery = client.post(f"/api/incidents/{incident_id}/approve", json={"approved_by": "operator"})
    simulation = client.post("/api/simulations/cpu", json={"duration_seconds": 3})
    assert recovery.status_code == 403
    assert simulation.status_code == 403


def test_approved_restart_is_allowlisted_and_verified(api, monkeypatch) -> None:
    import docker

    client, sessions = api
    incident_id = create_incident(sessions)

    class Container:
        labels = {"com.docker.compose.service": "order-api"}
        restarted = False
        status = "running"

        def restart(self, timeout):
            self.restarted = timeout == 5

        def reload(self):
            return None

    container = Container()

    class DockerClient:
        containers = None

        def __init__(self):
            self.containers = self

        def get(self, name):
            assert name == "sentinel-order-api"
            return container

    monkeypatch.setattr(main, "LOCAL_TEST_MODE", True)
    monkeypatch.setattr(docker, "from_env", lambda timeout: DockerClient())
    monkeypatch.setattr(main, "_http_json", lambda url, timeout=2: {"status": "healthy", "database": "healthy"})
    monkeypatch.setattr(main, "_verification_metrics", lambda session: {"error_rate": 0, "api_latency_ms": 100, "cpu_percent": 20, "memory_percent": 40, "telemetry_scope": "order-api-container"})

    response = client.post(f"/api/incidents/{incident_id}/approve", json={"approved_by": "on-call"})
    assert response.status_code == 200
    result = response.json()
    assert container.restarted is True
    assert result["status"] == "resolved"
    assert result["executed_action"] == "restart_authorized_test_container"
    assert result["verification"]["outcome"] == "successful"


def test_container_without_compose_allowlist_label_is_not_restarted(api, monkeypatch) -> None:
    import docker

    client, sessions = api
    incident_id = create_incident(sessions)

    class Container:
        labels = {"com.docker.compose.service": "database"}
        restarted = False

        def restart(self, timeout):
            self.restarted = True

    container = Container()

    class DockerClient:
        containers = None

        def __init__(self):
            self.containers = self

        def get(self, name):
            return container

    monkeypatch.setattr(main, "LOCAL_TEST_MODE", True)
    monkeypatch.setattr(docker, "from_env", lambda timeout: DockerClient())
    response = client.post(f"/api/incidents/{incident_id}/approve", json={"approved_by": "on-call"})

    assert response.status_code == 200
    assert container.restarted is False
    assert response.json()["executed_action"] is None
    assert response.json()["verification"]["outcome"] == "unsuccessful"


def test_restart_is_blocked_when_pre_action_health_check_is_unavailable(api, monkeypatch) -> None:
    import docker

    client, sessions = api
    incident_id = create_incident(sessions)

    class Container:
        labels = {"com.docker.compose.service": "order-api"}
        status = "running"
        restarted = False

        def restart(self, timeout):
            self.restarted = True

        def reload(self):
            return None

    container = Container()

    class DockerClient:
        containers = None

        def __init__(self):
            self.containers = self

        def get(self, name):
            return container

    def unavailable_health(url: str, timeout: float = 2.0):
        raise ConnectionError("health endpoint unavailable")

    monkeypatch.setattr(main, "LOCAL_TEST_MODE", True)
    monkeypatch.setattr(docker, "from_env", lambda timeout: DockerClient())
    monkeypatch.setattr(main, "_http_json", unavailable_health)
    monkeypatch.setattr(main.time, "sleep", lambda seconds: None)

    response = client.post(f"/api/incidents/{incident_id}/approve", json={"approved_by": "on-call"})
    assert response.status_code == 200
    assert container.restarted is False
    assert response.json()["executed_action"] is None
    assert response.json()["verification"]["outcome"] == "unsuccessful"
    assert response.json()["status"] == "recovery_failed"


def test_duplicate_active_incident_is_updated_not_duplicated(api) -> None:
    _, sessions = api
    with sessions() as session:
        first = main._open_incident(session, "order-api", "api_failure", "warning", "First observation", {"error_rate": 6})
        second = main._open_incident(session, "order-api", "api_failure", "critical", "Updated observation", {"error_rate": 30})
        assert first.id == second.id
        assert session.scalar(select(func.count()).select_from(Incident).where(Incident.kind == "api_failure")) == 1


def test_investigation_uses_deterministic_evidence_and_uncalibrated_confidence(api, monkeypatch) -> None:
    client, sessions = api
    incident_id = create_incident(sessions)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(main, "_http_json", lambda url, timeout=2: [{"event": "request_error", "status": 503}])

    response = client.post(f"/api/incidents/{incident_id}/investigate", json={})
    assert response.status_code == 200
    result = response.json()
    assert result["source"] == "deterministic"
    assert result["confidence_estimate"] is None
    assert result["confidence_label"] == "not calibrated"
    assert result["supporting_evidence"]


def test_ml_endpoints_persist_predictions_and_auto_investigate(api, monkeypatch) -> None:
    client, sessions = api
    monkeypatch.setattr(
        main,
        "predict_anomaly",
        lambda metrics, data_source="live": {
            "is_anomaly": True,
            "model_anomaly": True,
            "anomaly_score": 0.42,
            "model_name": "IsolationForest",
            "model_status": "trained",
            "model_version": "test-version",
            "method": "isolation_forest",
            "threshold_reasons": [],
            "missing_features": [],
            "data_source": data_source,
            "deployment_eligible": True,
            "alert_eligible": True,
        },
    )

    response = client.post(
        "/api/ml/predict",
        json={"metrics": {"cpu_percent": 92.5, "memory_percent": 85.2}, "data_source": "simulated"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["is_anomaly"] is True
    assert payload["data_source"] == "simulated"
    assert payload["incident_id"] is not None
    with sessions() as session:
        saved = session.get(MLPrediction, payload["prediction_id"])
        incident = session.get(Incident, payload["incident_id"])
        assert saved is not None
        assert saved.data_source == "simulated"
        assert saved.incident_id == incident.id
        assert incident.status == "investigating"
        assert incident.evidence["investigation_source"] == "deterministic"


def test_ml_prediction_rejects_invalid_metrics_and_handles_missing_features(api, monkeypatch) -> None:
    client, sessions = api
    invalid = client.post("/api/ml/predict", json={"metrics": {"cpu_percent": 101}})
    assert invalid.status_code == 422

    monkeypatch.setattr(
        main,
        "predict_anomaly",
        lambda metrics, data_source="live": {
            "is_anomaly": False,
            "model_anomaly": False,
            "anomaly_score": None,
            "model_name": "IsolationForest",
            "model_status": "missing_features",
            "model_version": "test-version",
            "method": "threshold_fallback",
            "threshold_reasons": [],
            "missing_features": ["cpu_percent"],
            "data_source": data_source,
        },
    )
    response = client.post("/api/ml/predict", json={"active_connections": 5})
    assert response.status_code == 200
    assert response.json()["model_status"] == "missing_features"
    assert response.json()["data_source"] == "live"
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(MLPrediction)) == 1


def test_model_only_advisory_prediction_does_not_open_incident(api, monkeypatch) -> None:
    client, sessions = api
    monkeypatch.setattr(
        main,
        "predict_anomaly",
        lambda metrics, data_source="live": {
            "is_anomaly": True,
            "model_anomaly": True,
            "anomaly_score": 0.3,
            "model_name": "IsolationForest",
            "model_status": "trained",
            "model_version": "test-version",
            "method": "isolation_forest",
            "threshold_reasons": [],
            "missing_features": [],
            "data_source": data_source,
            "deployment_eligible": False,
            "alert_eligible": False,
            "severity": "LOW",
            "detection_reason": "Advisory signal only",
        },
    )
    response = client.post("/api/ml/predict", json={"cpu_percent": 70})
    assert response.status_code == 200
    assert response.json()["is_anomaly"] is True
    assert response.json()["alert_eligible"] is False
    assert response.json()["incident_id"] is None
    with sessions() as session:
        prediction = session.get(MLPrediction, response.json()["prediction_id"])
        assert prediction.model_version == "test-version"
        assert session.scalar(select(func.count()).select_from(Incident)) == 0


def test_ml_prediction_requires_aware_non_future_timestamp(api) -> None:
    client, _ = api
    naive = client.post(
        "/api/ml/predict",
        json={"metrics": {"cpu_percent": 30}, "observed_at": "2026-12-05T11:00:00"},
    )
    future = client.post(
        "/api/ml/predict",
        json={"metrics": {"cpu_percent": 30}, "observed_at": "2099-12-05T11:00:00Z"},
    )
    assert naive.status_code == 422
    assert future.status_code == 422


def test_ml_status_info_and_evaluation_endpoints(api) -> None:
    client, _ = api
    status = client.get("/api/ml/status")
    assert status.status_code == 200
    assert status.json()["readiness"] == "advisory"
    assert status.json()["deployment_eligible"] is False
    info = client.get("/api/ml/model-info")
    assert info.status_code == 200
    assert info.json()["model_name"] == "IsolationForest"
    evaluation = client.get("/api/ml/evaluation")
    assert evaluation.status_code == 200
    assert "optimization" in evaluation.json()