from collections.abc import Generator
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend import main
from backend.adaptive import AdaptiveDriftMonitor
from backend.auth import Principal, require_roles
from backend.database import Base, get_session
from backend.models import (
    AuditEvent,
    Incident,
    IncidentFeedback,
    IncidentTelemetryEvidence,
    ShadowPrediction,
    TelemetryObservation,
)
from backend.telemetry import incident_event_metrics, population_stability_index, validate_observation_values
from backend.telemetry_adapters import SystemTelemetryAdapter, application_observations, parse_prometheus_text


@pytest.fixture
def api(tmp_path, monkeypatch) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    test_engine = create_engine(f"sqlite:///{tmp_path / 'shadow.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(test_engine)
    testing_sessions = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    def override_session():
        with testing_sessions() as session:
            yield session

    main.app.dependency_overrides[get_session] = override_session
    monkeypatch.setattr(main, "adaptive_drift_monitor", AdaptiveDriftMonitor())
    test_principal = Principal("test-reviewer", frozenset({"administrator"}))
    for role in ("viewer", "operator", "administrator"):
        main.app.dependency_overrides[require_roles(role)] = lambda principal=test_principal: principal
    monkeypatch.setenv("SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS", "0")
    with TestClient(main.app) as client:
        yield client, testing_sessions
    main.app.dependency_overrides.clear()
    test_engine.dispose()


def headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-token", "X-Reviewer-Id": "reviewer-test"}


def observation(
    metric_name: str = "cpu_utilization",
    metric_value: float | None = 42.0,
    unit: str = "%",
    timestamp: datetime | None = None,
    data_source: str = "manual",
) -> dict[str, object]:
    return {
        "service_id": "orders",
        "host_id": "host-a",
        "metric_name": metric_name,
        "metric_value": metric_value,
        "unit": unit,
        "timestamp": (timestamp or datetime.now(timezone.utc)).isoformat(),
        "data_source": data_source,
        "collection_interval_seconds": 10,
    }


def test_metric_units_and_ranges_are_strict_and_do_not_mix_metric_types() -> None:
    validate_observation_values("network_receive_bytes_per_second", 1024, "bytes/s")
    with pytest.raises(ValueError, match="requires unit"):
        validate_observation_values("network_receive_bytes_per_second", 1024, "requests/s")
    with pytest.raises(ValueError, match="<= 100"):
        validate_observation_values("memory_utilization", 101, "%")
    with pytest.raises(ValueError, match="Unsupported"):
        validate_observation_values("cpu_percent", 30, "%")


def test_ingestion_persists_traceable_shadow_prediction_and_does_not_open_incident(api, monkeypatch) -> None:
    client, sessions = api
    monkeypatch.setattr(
        main,
        "predict_anomaly",
        lambda metrics, data_source="live": {
            "is_anomaly": True,
            "model_anomaly": True,
            "anomaly_score": 0.25,
            "model_name": "IsolationForest",
            "model_version": "cpu-model-v1",
            "model_status": "trained",
            "detection_reason": "Advisory CPU score",
        },
    )
    response = client.post(
        "/api/telemetry/observations",
        headers=headers(),
        json={"observations": [observation()]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["accepted"] == 1
    prediction = body["shadow_predictions"][0]
    assert prediction["detector_decision"] == "advisory_anomaly"
    assert prediction["model_version"] == "cpu-model-v1"
    assert prediction["observation"]["metric_name"] == "cpu_utilization"
    with sessions() as session:
        saved = session.get(ShadowPrediction, prediction["id"])
        assert saved.source_data["observation_id"] == prediction["observation"]["id"]
        assert session.scalar(select(func.count()).select_from(Incident)) == 0
    assert client.get("/api/telemetry/shadow").json()[0]["id"] == prediction["id"]


def test_duplicate_missing_and_delayed_observations_are_handled_without_scoring(api) -> None:
    client, sessions = api
    missing = observation("disk_read_bytes_per_second", None, "bytes/s")
    delayed = observation(
        "memory_utilization",
        60,
        "%",
        datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    request_body = {"observations": [missing, delayed]}
    first = client.post("/api/telemetry/observations", headers=headers(), json=request_body)
    assert first.status_code == 200
    assert first.json()["missing"] == 1
    assert first.json()["delayed"] == 1
    assert {item["detector_decision"] for item in first.json()["shadow_predictions"]} == {
        "missing_input",
        "suppressed_delayed",
    }
    repeated = client.post("/api/telemetry/observations", headers=headers(), json=request_body)
    assert repeated.status_code == 200
    assert repeated.json()["duplicates"] == 2
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(TelemetryObservation)) == 2
        assert session.scalar(select(func.count()).select_from(ShadowPrediction)) == 2


def test_ingestion_rejects_bad_units_future_or_naive_timestamps(api) -> None:
    client, _ = api
    bad_unit = observation("network_receive_bytes_per_second", 100, "MB/s")
    future = observation(timestamp=datetime.now(timezone.utc) + timedelta(minutes=1))
    naive = observation()
    naive["timestamp"] = datetime.now().replace(tzinfo=None).isoformat()
    for record in (bad_unit, future, naive):
        response = client.post("/api/telemetry/observations", headers=headers(), json={"observations": [record]})
        assert response.status_code == 422


def test_writes_require_configured_bearer_token(api, monkeypatch) -> None:
    client, _ = api
    main.app.dependency_overrides.pop(require_roles("operator"), None)
    assert client.post("/api/telemetry/observations", json={"observations": [observation()]}).status_code == 401
    for key in ("SENTINEL_OIDC_ISSUER", "SENTINEL_OIDC_AUDIENCE", "SENTINEL_OIDC_JWKS_URL"):
        monkeypatch.delenv(key, raising=False)
    response = client.post("/api/telemetry/observations", headers=headers(), json={"observations": [observation()]})
    assert response.status_code == 503


def test_prometheus_adapter_requires_identity_labels_and_maps_only_known_units() -> None:
    content = """# HELP sentinel_cpu_utilization_percent CPU
# TYPE sentinel_cpu_utilization_percent gauge
sentinel_cpu_utilization_percent{service_id="orders",host_id="node-1"} 55
sentinel_cpu_utilization_percent 45
unmapped_metric{service_id="orders",host_id="node-1"} 4
"""
    records, ignored = parse_prometheus_text(content, 15)
    assert len(records) == 1
    assert ignored == 2
    assert records[0]["metric_name"] == "cpu_utilization"
    assert records[0]["unit"] == "%"
    assert records[0]["service_id"] == "orders"


def test_system_and_application_adapters_emit_normalized_observation_shapes(monkeypatch) -> None:
    monkeypatch.setattr("backend.telemetry_adapters.psutil.cpu_percent", lambda interval=None: 13)
    monkeypatch.setattr("backend.telemetry_adapters.psutil.virtual_memory", lambda: SimpleNamespace(percent=50))
    monkeypatch.setattr("backend.telemetry_adapters.psutil.disk_usage", lambda path: SimpleNamespace(percent=70))
    monkeypatch.setattr("backend.telemetry_adapters.psutil.disk_io_counters", lambda: None)
    monkeypatch.setattr("backend.telemetry_adapters.psutil.net_io_counters", lambda: None)
    records = SystemTelemetryAdapter().collect(host_id="test-host")
    assert len(records) == 7
    assert records[0]["metric_name"] == "cpu_utilization"
    assert next(item for item in records if item["metric_name"] == "disk_read_bytes_per_second")["metric_value"] is None
    application = application_observations(
        {"api_latency_ms": 25, "error_rate": 0, "request_rate": 2},
        {"status": "healthy"},
        "orders",
        "test-host",
        10,
    )
    assert {item["metric_name"] for item in application} == {
        "api_response_latency_ms",
        "http_error_rate",
        "request_rate",
        "service_availability",
    }
    assert next(item for item in application if item["metric_name"] == "service_availability")["metric_value"] == 1


def test_correlated_metric_alerts_share_incident_and_preserve_evidence(api) -> None:
    client, sessions = api
    time_now = datetime.now(timezone.utc)
    first = observation("cpu_utilization", 95, timestamp=time_now - timedelta(seconds=1))
    second = observation("memory_utilization", 96, timestamp=time_now - timedelta(seconds=2))
    response = client.post(
        "/api/telemetry/observations",
        headers=headers(),
        json={"observations": [first, second]},
    )
    assert response.status_code == 200
    assert response.json()["incident_correlation"]["candidate_observations"] == 2
    with sessions() as session:
        incidents = session.scalars(select(Incident).where(Incident.kind == "correlated_telemetry")).all()
        assert len(incidents) == 1
        assert incidents[0].root_cause is None
        assert len(incidents[0].evidence["observations"]) == 2
        assert session.scalar(
            select(func.count()).select_from(IncidentTelemetryEvidence).where(
                IncidentTelemetryEvidence.incident_id == incidents[0].id
            )
        ) == 2
        assert session.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.action == "telemetry_alert_correlated")) == 1


def test_distinct_telemetry_alerts_outside_correlation_window_are_not_merged(api) -> None:
    client, sessions = api
    now = datetime.now(timezone.utc)
    first = observation("cpu_utilization", 95, timestamp=now - timedelta(seconds=500))
    first["collection_interval_seconds"] = 600
    second = observation("cpu_utilization", 96, timestamp=now - timedelta(seconds=1))
    second["collection_interval_seconds"] = 600
    response = client.post(
        "/api/telemetry/observations",
        headers=headers(),
        json={"observations": [first, second]},
    )
    assert response.status_code == 200
    assert response.json()["incident_correlation"]["candidate_observations"] == 2
    with sessions() as session:
        incidents = session.scalars(select(Incident).where(Incident.kind == "correlated_telemetry")).all()
        assert len(incidents) == 2
        assert all(len(incident.evidence["observations"]) == 1 for incident in incidents)


def test_normalized_values_are_exported_as_labeled_prometheus_gauges(api) -> None:
    client, _ = api
    response = client.post(
        "/api/telemetry/observations",
        headers=headers(),
        json={
            "observations": [
                observation("disk_utilization", 71, "%"),
                observation("network_receive_bytes_per_second", 1024, "bytes/s"),
            ]
        },
    )
    assert response.status_code == 200
    exposition = client.get("/metrics").text
    assert 'sentinel_disk_utilization_percent{host_id="host-a",scope="unknown",service_id="orders"} 71.0' in exposition
    assert 'sentinel_network_receive_bytes_per_second{host_id="host-a",scope="unknown",service_id="orders"} 1024.0' in exposition


def test_delayed_and_missing_observations_do_not_overwrite_current_prometheus_gauge(api) -> None:
    client, _ = api
    now = datetime.now(timezone.utc)
    current = observation("cpu_utilization", 64, timestamp=now)
    delayed = observation("cpu_utilization", 12, timestamp=now - timedelta(minutes=2))
    missing = observation("cpu_utilization", None, timestamp=now - timedelta(minutes=3))
    for item in (current, delayed, missing):
        item["service_id"] = "gauge-ordering-test"
        response = client.post(
            "/api/telemetry/observations",
            headers=headers(),
            json={"observations": [item]},
        )
        assert response.status_code == 200

    exposition = client.get("/metrics").text
    assert 'sentinel_cpu_utilization_percent{host_id="host-a",scope="unknown",service_id="gauge-ordering-test"} 64.0' in exposition


def test_prometheus_collection_persists_idempotent_source_records(api, monkeypatch) -> None:
    client, sessions = api
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(main, "PROMETHEUS_URL", "http://prometheus:9090")
    monkeypatch.setattr(
        main,
        "query_prometheus_observations",
        lambda url, interval: [
            {
                "service_id": "orders",
                "host_id": "node-a",
                "metric_name": "cpu_utilization",
                "metric_value": 42.0,
                "unit": "%",
                "timestamp": now,
                "data_source": "prometheus",
                "collection_interval_seconds": 30,
            }
        ],
    )
    first = client.post("/api/telemetry/prometheus/collect")
    assert first.status_code == 200
    assert first.json()["accepted"] == 1
    repeated = client.post("/api/telemetry/prometheus/collect")
    assert repeated.status_code == 200
    assert repeated.json()["duplicates"] == 1
    with sessions() as session:
        prediction = session.scalar(select(ShadowPrediction))
        observation_row = session.get(TelemetryObservation, prediction.observation_id)
        assert observation_row is not None
        assert observation_row.data_source == "prometheus"
        assert observation_row.metric_value == 42


def test_recovery_recommendation_is_allowlisted_and_never_executable(api) -> None:
    client, _ = api
    response = client.post(
        "/api/telemetry/observations",
        headers=headers(),
        json={"observations": [observation("service_availability", 0.0, "ratio")]},
    )
    assert response.status_code == 200
    incident = client.get("/api/incidents").json()[0]
    recommendation = client.get(f"/api/incidents/{incident['id']}/recovery-recommendation")
    assert recommendation.status_code == 200
    body = recommendation.json()
    assert body["autonomous_recovery_enabled"] is False
    assert body["approval_required"] is True
    assert body["pre_action_health_check_required"] is True
    assert body["post_action_health_check_required"] is True
    assert all(item["allowlisted"] and item["execution_available"] is False for item in body["recommendations"])


def test_feedback_is_auditable_idempotent_and_not_training_data(api, monkeypatch) -> None:
    client, sessions = api
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        main,
        "predict_anomaly",
        lambda metrics, data_source="live": {
            "is_anomaly": True,
            "model_anomaly": True,
            "anomaly_score": 0.5,
            "model_name": "IsolationForest",
            "model_version": "cpu-model-v1",
            "model_status": "trained",
            "detection_reason": "Shadow candidate",
        },
    )
    ingested = client.post("/api/telemetry/observations", headers=headers(), json={"observations": [observation(timestamp=now)]})
    prediction_id = ingested.json()["shadow_predictions"][0]["id"]
    feedback = {
        "prediction_id": prediction_id,
        "classification": "true_positive",
        "reviewer_id": "reviewer-test",
        "incident_reference": "INC-ops-77",
        "incident_occurred_at": (now - timedelta(seconds=30)).isoformat(),
        "supporting_evidence": {"ticket": "INC-ops-77", "note": "confirmed by on-call"},
        "idempotency_key": "test-feedback-key-001",
    }
    response = client.post("/api/feedback", headers=headers(), json=feedback)
    assert response.status_code == 200
    assert response.json()["training_eligible"] is False
    assert response.json()["reviewer_id"] == "test-reviewer"
    assert response.json()["original_prediction"]["model_version"] == "cpu-model-v1"
    duplicate = client.post("/api/feedback", headers=headers(), json={**feedback, "idempotency_key": "test-feedback-key-002"})
    assert duplicate.status_code == 409
    with sessions() as session:
        saved = session.scalar(select(IncidentFeedback))
        audit = session.scalar(select(AuditEvent).where(AuditEvent.action == "shadow_feedback_submitted"))
        assert saved is not None
        assert saved.supporting_evidence["ticket"] == "INC-ops-77"
        assert audit is not None
        assert audit.actor == "test-reviewer"
    assert client.get("/api/feedback", headers=headers()).status_code == 200
    assert "text/csv" in client.get("/api/feedback/export", headers=headers()).headers["content-type"]


def test_event_evaluation_reports_reviewed_incidents_and_unlabeled_metrics_as_unknown(api, monkeypatch) -> None:
    client, _ = api
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(
        main,
        "predict_anomaly",
        lambda metrics, data_source="live": {
            "is_anomaly": True,
            "model_anomaly": True,
            "anomaly_score": 0.4,
            "model_name": "IsolationForest",
            "model_version": "cpu-v1",
            "model_status": "trained",
            "detection_reason": "test",
        },
    )
    ingested = client.post("/api/telemetry/observations", headers=headers(), json={"observations": [observation(timestamp=now)]})
    prediction_id = ingested.json()["shadow_predictions"][0]["id"]
    client.post(
        "/api/feedback",
        headers=headers(),
        json={
            "prediction_id": prediction_id,
            "classification": "true_positive",
            "incident_reference": "INC-123",
            "incident_occurred_at": (now - timedelta(minutes=2)).isoformat(),
            "idempotency_key": "event-feedback-key-001",
        },
    )
    client.post(
        "/api/feedback",
        headers=headers(),
        json={
            "classification": "missed_incident",
            "incident_reference": "INC-124",
            "incident_occurred_at": (now - timedelta(minutes=1)).isoformat(),
            "idempotency_key": "event-feedback-key-002",
        },
    )
    result = client.get("/api/evaluation/events").json()
    assert result["incident_precision"] == 1
    assert result["incident_recall"] == 0.5
    assert result["mean_detection_delay_seconds"] == 120
    assert result["missed_incidents"] == 1
    assert result["observation_level"]["false_positive_rate"] is None
    assert result["pr_auc"] is None


def test_event_evaluation_joins_feedback_provenance_without_n_plus_one_queries(api) -> None:
    client, sessions = api
    with sessions() as session:
        now = datetime.now(timezone.utc)
        for index in range(10):
            source = TelemetryObservation(
                service_id="orders",
                host_id="host-a",
                metric_name="cpu_utilization",
                metric_value=40 + index,
                unit="%",
                timestamp=now + timedelta(seconds=index),
                data_source="benchmark",
                collection_interval_seconds=10,
                observation_status="on_time",
            )
            session.add(source)
            session.flush()
            prediction = ShadowPrediction(
                observation_id=source.id,
                detector_name="test-detector",
                model_version="test-v1",
                detector_decision="advisory_anomaly",
                anomaly_score=0.5,
                explanation="test",
                source_data={},
            )
            session.add(prediction)
            session.flush()
            session.add(
                IncidentFeedback(
                    prediction_id=prediction.id,
                    classification="true_positive",
                    reviewer_id="reviewer",
                    incident_reference=f"INC-{index}",
                    supporting_evidence={},
                    original_prediction={},
                    idempotency_key=f"join-feedback-{index}",
                )
            )
        session.commit()

    statements: list[str] = []
    engine = sessions.kw["bind"]

    def record_statement(connection, cursor, statement, parameters, context, executemany) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_statement)
    try:
        response = client.get("/api/evaluation/events")
    finally:
        event.remove(engine, "before_cursor_execute", record_statement)

    assert response.status_code == 200
    assert len(statements) == 3


def test_drift_reports_missingness_and_psi_without_retraining(api) -> None:
    client, sessions = api
    now = datetime.now(timezone.utc)
    with sessions() as session:
        for index in range(40):
            timestamp = now - timedelta(days=2, minutes=index)
            session.add(
                TelemetryObservation(
                    service_id="orders",
                    host_id="host-a",
                    metric_name="cpu_utilization",
                    metric_value=float(index),
                    unit="%",
                    timestamp=timestamp,
                    data_source="manual",
                    collection_interval_seconds=10,
                    observation_status="on_time",
                )
            )
        for index in range(10):
            session.add(
                TelemetryObservation(
                    service_id="orders",
                    host_id="host-a",
                    metric_name="cpu_utilization",
                    metric_value=None if index == 0 else 95.0,
                    unit="%",
                    timestamp=now - timedelta(minutes=index),
                    data_source="manual",
                    collection_interval_seconds=10,
                    observation_status="missing" if index == 0 else "on_time",
                )
            )
        session.commit()
    result = client.get("/api/telemetry/drift").json()
    cpu = next(item for item in result["results"] if item["metric_name"] == "cpu_utilization")
    assert cpu["psi"] is not None
    assert cpu["current_missing_rate"] == 0.1
    assert cpu["drift_alert"] is True
    assert result["automatic_retraining"] is False


def test_retention_dry_run_and_confirm_preserve_feedback_audit(api, monkeypatch) -> None:
    client, sessions = api
    monkeypatch.setenv("SENTINEL_TELEMETRY_RETENTION_DAYS", "30")
    old_timestamp = datetime.now(timezone.utc) - timedelta(days=40)
    with sessions() as session:
        observation_row = TelemetryObservation(
            service_id="orders",
            host_id="host-a",
            metric_name="cpu_utilization",
            metric_value=99,
            unit="%",
            timestamp=old_timestamp,
            data_source="manual",
            collection_interval_seconds=10,
            observation_status="on_time",
        )
        session.add(observation_row)
        session.flush()
        prediction = ShadowPrediction(
            observation_id=observation_row.id,
            detector_name="test-detector",
            model_version="test-v1",
            detector_decision="advisory_anomaly",
            anomaly_score=6,
            explanation="test evidence",
            source_data={"observation_id": observation_row.id},
        )
        session.add(prediction)
        session.flush()
        feedback = IncidentFeedback(
            prediction_id=prediction.id,
            classification="true_positive",
            reviewer_id="reviewer",
            reviewed_at=datetime.now(timezone.utc),
            incident_reference="INC-retention",
            supporting_evidence={"case": "preserve"},
            original_prediction={"model_version": "test-v1", "source_data": {"observation_id": observation_row.id}},
            idempotency_key="retention-feedback-001",
        )
        session.add(feedback)
        session.commit()
        observation_id = observation_row.id
        prediction_id = prediction.id

    dry_run = client.post("/api/admin/retention/prune", json={"confirm": False})
    assert dry_run.status_code == 200
    assert dry_run.json()["dry_run"] is True
    assert dry_run.json()["observations"] == 1
    with sessions() as session:
        assert session.get(TelemetryObservation, observation_id) is not None

    confirmed = client.post("/api/admin/retention/prune", json={"confirm": True})
    assert confirmed.status_code == 200
    assert confirmed.json()["dry_run"] is False
    assert confirmed.json()["predictions"] == 1
    assert confirmed.json()["feedback_records"] == 1
    with sessions() as session:
        assert session.get(TelemetryObservation, observation_id) is None
        assert session.get(ShadowPrediction, prediction_id) is None
        preserved = session.scalar(select(IncidentFeedback))
        assert preserved is not None
        assert preserved.prediction_id is None
        assert preserved.original_prediction["model_version"] == "test-v1"
        assert session.scalar(
            select(AuditEvent).where(AuditEvent.action == "telemetry_retention_pruned")
        ) is not None


def test_population_stability_index_and_feedback_event_counts() -> None:
    assert population_stability_index([1, 2, 3, 4], [20, 30, 40]) is not None
    result = incident_event_metrics(
        [
            {"classification": "true_positive"},
            {"classification": "false_positive", "service_id": "orders"},
            {"classification": "missed_incident"},
        ],
        duplicate_alerts=2,
        service_exposure_days={"orders": 2},
    )
    assert result["incident_precision"] == 0.5
    assert result["incident_recall"] == 0.5
    assert result["false_alerts_per_service_day"] == {"orders": 0.5}
    assert result["duplicate_alerts_suppressed"] == 2
