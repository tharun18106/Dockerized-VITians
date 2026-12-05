from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

try:
    from .database import Base
except ImportError:
    from database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MetricSample(Base):
    __tablename__ = "metric_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    cpu_percent: Mapped[float] = mapped_column(Float)
    memory_percent: Mapped[float] = mapped_column(Float)
    order_metrics_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    api_latency_ms: Mapped[float] = mapped_column(Float)
    probe_latency_ms: Mapped[float] = mapped_column(Float, default=0)
    probe_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_rate: Mapped[float] = mapped_column(Float)
    request_rate: Mapped[float] = mapped_column(Float)
    active_connections: Mapped[int | None] = mapped_column(Integer, nullable=True)
    restart_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    telemetry_scope: Mapped[str] = mapped_column(String(32), default="host")
    anomaly: Mapped[bool] = mapped_column(default=False)
    anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ml_model_anomaly: Mapped[bool] = mapped_column(Boolean, default=False)
    ml_anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ml_model_status: Mapped[str] = mapped_column(String(32), default="unavailable")
    detector_status: Mapped[str] = mapped_column(String(32), default="warming_up")
    detector_method: Mapped[str] = mapped_column(String(40), default="warmup_thresholds")
    baseline_samples: Mapped[int] = mapped_column(Integer, default=0)


class MLPrediction(Base):
    __tablename__ = "ml_predictions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    data_source: Mapped[str] = mapped_column(String(16))
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    is_anomaly: Mapped[bool] = mapped_column(Boolean)
    anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    model_status: Mapped[str] = mapped_column(String(32))
    model_version: Mapped[str] = mapped_column(String(80), default="unknown")
    method: Mapped[str] = mapped_column(String(40))
    incident_id: Mapped[int | None] = mapped_column(ForeignKey("incidents.id"), nullable=True, index=True)


class TelemetryObservation(Base):
    __tablename__ = "telemetry_observations"
    __table_args__ = (
        UniqueConstraint(
            "service_id",
            "host_id",
            "scope",
            "metric_name",
            "timestamp",
            "data_source",
            name="uq_telemetry_observation_identity",
        ),
        Index("ix_telemetry_service_metric_time", "service_id", "metric_name", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[str] = mapped_column(String(120), index=True)
    host_id: Mapped[str] = mapped_column(String(120), index=True)
    scope: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), index=True)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(String(32))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    data_source: Mapped[str] = mapped_column(String(40), index=True)
    collection_interval_seconds: Mapped[float] = mapped_column(Float)
    observation_status: Mapped[str] = mapped_column(String(16), default="on_time")
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ShadowPrediction(Base):
    __tablename__ = "shadow_predictions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    observation_id: Mapped[int] = mapped_column(
        ForeignKey("telemetry_observations.id"),
        unique=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    detector_name: Mapped[str] = mapped_column(String(80))
    model_version: Mapped[str] = mapped_column(String(80), default="unavailable")
    detector_decision: Mapped[str] = mapped_column(String(32))
    anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    explanation: Mapped[str] = mapped_column(Text)
    source_data: Mapped[dict[str, Any]] = mapped_column(JSON)


class IncidentFeedback(Base):
    __tablename__ = "incident_feedback"
    __table_args__ = (
        UniqueConstraint("prediction_id", name="uq_feedback_prediction"),
        UniqueConstraint("idempotency_key", name="uq_feedback_idempotency"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    prediction_id: Mapped[int | None] = mapped_column(ForeignKey("shadow_predictions.id"), nullable=True, index=True)
    classification: Mapped[str] = mapped_column(String(32), index=True)
    reviewer_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    incident_reference: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    incident_occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    supporting_evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    original_prediction: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(80))


class Incident(Base):
    __tablename__ = "incidents"
    __table_args__ = (Index("ix_incident_service_status_created", "service", "status", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service: Mapped[str] = mapped_column(String(80), index=True)
    severity: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    kind: Mapped[str] = mapped_column(String(80))
    summary: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    root_cause: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommended_action: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    executed_action: Mapped[str | None] = mapped_column(String(80), nullable=True)
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    audit_events: Mapped[list["AuditEvent"]] = relationship(back_populates="incident")
    telemetry_evidence: Mapped[list["IncidentTelemetryEvidence"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
    )


class IncidentTelemetryEvidence(Base):
    __tablename__ = "incident_telemetry_evidence"
    __table_args__ = (
        UniqueConstraint("incident_id", "observation_id", name="uq_incident_telemetry_link"),
        Index("ix_incident_telemetry_observation", "observation_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id"), index=True)
    observation_id: Mapped[int] = mapped_column(ForeignKey("telemetry_observations.id"), index=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    incident: Mapped[Incident] = relationship(back_populates="telemetry_evidence")


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_action_timestamp", "action", "timestamp"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int | None] = mapped_column(ForeignKey("incidents.id"), nullable=True, index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)
    actor: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(80))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    incident: Mapped[Incident | None] = relationship(back_populates="audit_events")


class AdaptiveBaselineVersion(Base):
    __tablename__ = "adaptive_baseline_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    method: Mapped[str] = mapped_column(String(80))
    sample_count: Mapped[int] = mapped_column(Integer)
    profiles: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_feedback_ids: Mapped[list[int]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(32), default="unvalidated_candidate")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, index=True)


class AdaptiveDriftEvent(Base):
    __tablename__ = "adaptive_drift_events"
    __table_args__ = (
        Index("ix_adaptive_drift_series_time", "service_id", "host_id", "scope", "metric_name", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[str] = mapped_column(String(120), index=True)
    host_id: Mapped[str] = mapped_column(String(120), index=True)
    scope: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), index=True)
    unit: Mapped[str] = mapped_column(String(32))
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    detector_name: Mapped[str] = mapped_column(String(40), default="River ADWIN")
    detector_version: Mapped[str] = mapped_column(String(20))
    previous_estimate: Mapped[float] = mapped_column(Float)
    current_estimate: Mapped[float] = mapped_column(Float)
    window_width: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(32), default="advisory_drift")
    baseline_version: Mapped[str | None] = mapped_column(String(80), nullable=True)


class SchemaVersion(Base):
    __tablename__ = "schema_versions"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)