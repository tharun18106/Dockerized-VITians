from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from backend.database import Base
from backend.models import (
    AuditEvent,
    Incident,
    IncidentFeedback,
    IncidentTelemetryEvidence,
    ShadowPrediction,
    TelemetryObservation,
    utc_now,
)
from backend.retention import prune_expired_telemetry


def test_confirmed_retention_preserves_feedback_and_incident_history(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'retention.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        observation = TelemetryObservation(
            service_id="orders",
            host_id="node-a",
            metric_name="cpu_utilization",
            metric_value=95,
            unit="%",
            timestamp=utc_now() - timedelta(days=31),
            data_source="prometheus",
            collection_interval_seconds=30,
        )
        incident = Incident(
            service="orders",
            severity="warning",
            status="resolved",
            kind="correlated_telemetry",
            summary="Historical review incident",
            evidence={"observations": [{"metric_name": "cpu_utilization", "metric_value": 95}]},
        )
        session.add_all([observation, incident])
        session.flush()
        prediction = ShadowPrediction(
            observation_id=observation.id,
            detector_name="median_mad",
            model_version="test-v1",
            detector_decision="advisory_anomaly",
            anomaly_score=4.2,
            explanation="Historical test prediction",
            source_data={"metric_value": 95},
        )
        session.add(prediction)
        session.flush()
        feedback = IncidentFeedback(
            prediction_id=prediction.id,
            classification="true_positive",
            reviewer_id="reviewer-1",
            incident_reference="INC-1",
            original_prediction={"decision": "advisory_anomaly"},
            idempotency_key="retention-feedback-1",
        )
        session.add_all(
            [
                feedback,
                IncidentTelemetryEvidence(incident_id=incident.id, observation_id=observation.id),
            ]
        )
        session.commit()
        observation_id = observation.id
        prediction_id = prediction.id
        feedback_id = feedback.id
        incident_id = incident.id

        dry_run = prune_expired_telemetry(session, retention_days=30, actor="admin")
        assert dry_run["dry_run"] is True
        assert dry_run["observations"] == 1
        assert dry_run["predictions"] == 1
        assert dry_run["feedback_records"] == 1
        assert dry_run["incident_evidence_links"] == 1
        assert session.get(TelemetryObservation, observation_id) is not None

        result = prune_expired_telemetry(session, retention_days=30, actor="admin", confirm=True)
        assert result["dry_run"] is False
        assert session.get(TelemetryObservation, observation_id) is None
        assert session.get(ShadowPrediction, prediction_id) is None
        retained_feedback = session.get(IncidentFeedback, feedback_id)
        assert retained_feedback is not None
        assert retained_feedback.prediction_id is None
        assert retained_feedback.original_prediction == {"decision": "advisory_anomaly"}
        assert session.get(Incident, incident_id) is not None
        assert session.scalar(select(func.count()).select_from(IncidentTelemetryEvidence)) == 0
        audit = session.scalar(select(AuditEvent).where(AuditEvent.action == "telemetry_retention_pruned"))
        assert audit is not None
        assert audit.actor == "admin"
    engine.dispose()
