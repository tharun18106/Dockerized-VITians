"""Explicit, auditable telemetry retention pruning."""

from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

try:
    from .models import AuditEvent, IncidentFeedback, IncidentTelemetryEvidence, ShadowPrediction, TelemetryObservation, utc_now
except ImportError:
    from models import AuditEvent, IncidentFeedback, IncidentTelemetryEvidence, ShadowPrediction, TelemetryObservation, utc_now


def prune_expired_telemetry(
    session: Session,
    retention_days: int,
    actor: str,
    confirm: bool = False,
) -> dict[str, Any]:
    if retention_days < 30:
        raise ValueError("Telemetry retention must be at least 30 days")
    cutoff = utc_now() - timedelta(days=retention_days)
    expired_observation_ids = select(TelemetryObservation.id).where(TelemetryObservation.timestamp < cutoff)
    expired_prediction_ids = select(ShadowPrediction.id).where(
        ShadowPrediction.observation_id.in_(expired_observation_ids)
    )
    observation_count = session.scalar(
        select(func.count()).select_from(TelemetryObservation).where(TelemetryObservation.id.in_(expired_observation_ids))
    ) or 0
    prediction_count = session.scalar(
        select(func.count()).select_from(ShadowPrediction).where(ShadowPrediction.id.in_(expired_prediction_ids))
    ) or 0
    feedback_count = session.scalar(
        select(func.count()).select_from(IncidentFeedback).where(IncidentFeedback.prediction_id.in_(expired_prediction_ids))
    ) or 0
    evidence_link_count = session.scalar(
        select(func.count()).select_from(IncidentTelemetryEvidence).where(
            IncidentTelemetryEvidence.observation_id.in_(expired_observation_ids)
        )
    ) or 0
    result = {
        "dry_run": not confirm,
        "retention_days": retention_days,
        "cutoff": cutoff.isoformat(),
        "observations": int(observation_count),
        "predictions": int(prediction_count),
        "feedback_records": int(feedback_count),
        "incident_evidence_links": int(evidence_link_count),
    }
    if not confirm:
        return result

    session.execute(
        update(IncidentFeedback)
        .where(IncidentFeedback.prediction_id.in_(expired_prediction_ids))
        .values(prediction_id=None)
        .execution_options(synchronize_session=False)
    )
    session.execute(
        delete(ShadowPrediction)
        .where(ShadowPrediction.observation_id.in_(expired_observation_ids))
        .execution_options(synchronize_session=False)
    )
    session.execute(
        delete(IncidentTelemetryEvidence)
        .where(IncidentTelemetryEvidence.observation_id.in_(expired_observation_ids))
        .execution_options(synchronize_session=False)
    )
    session.execute(
        delete(TelemetryObservation)
        .where(TelemetryObservation.id.in_(expired_observation_ids))
        .execution_options(synchronize_session=False)
    )
    session.add(
        AuditEvent(
            actor=actor,
            action="telemetry_retention_pruned",
            details={
                "retention_days": retention_days,
                "cutoff": cutoff.isoformat(),
                "observations": int(observation_count),
                "predictions": int(prediction_count),
                "feedback_records": int(feedback_count),
                "incident_evidence_links": int(evidence_link_count),
            },
        )
    )
    session.commit()
    return result
