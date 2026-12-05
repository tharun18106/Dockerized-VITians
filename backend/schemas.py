from datetime import datetime, timezone
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

try:
    from .telemetry import validate_observation_values
except ImportError:
    from telemetry import validate_observation_values


class ApprovalRequest(BaseModel):
    approved_by: str | None = Field(default=None, max_length=120)
    action: str = Field(default="restart_authorized_test_container", max_length=80)
    dry_run: bool = False
    expires_at: datetime | None = None


class RejectionRequest(BaseModel):
    rejected_by: str | None = Field(default=None, max_length=120)
    reason: str = Field(min_length=3, max_length=500)


class InvestigationResult(BaseModel):
    root_cause: str
    explanation: str
    supporting_evidence: list[str]
    recommended_action: Literal["restart_authorized_test_container", "inspect_logs", "observe"]
    confidence_estimate: float | None = Field(default=None, ge=0, le=1)
    confidence_label: str = "not calibrated"
    source: Literal["deterministic", "gemini"]


class SimulationRequest(BaseModel):
    duration_seconds: int = Field(default=8, ge=1, le=10)


class SimulationResult(BaseModel):
    scenario: str
    status: str
    duration_seconds: int
    note: str


class MetricResponse(BaseModel):
    timestamp: str
    cpu_percent: float
    memory_percent: float
    api_latency_ms: float
    error_rate: float
    request_rate: float
    active_connections: int | None
    restart_count: int | None
    anomaly: bool
    anomaly_score: float | None
    detector_status: str
    detector_method: str
    baseline_samples: int
    required_baseline_samples: int
    telemetry_scope: str


class TelemetryObservationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    host_id: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._:-]+$")
    scope: Literal["host", "container", "service", "unknown"] = "unknown"
    metric_name: str = Field(min_length=1, max_length=64)
    metric_value: float | None = Field(default=None, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=32)
    timestamp: datetime
    data_source: Literal["prometheus", "system", "application", "sentinel", "manual"]
    collection_interval_seconds: float = Field(gt=0, le=86400, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_metric_and_timestamp(self) -> "TelemetryObservationRequest":
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        if self.timestamp > datetime.now(timezone.utc):
            raise ValueError("timestamp cannot be in the future")
        if not math.isfinite(self.collection_interval_seconds):
            raise ValueError("collection_interval_seconds must be finite")
        validate_observation_values(self.metric_name, self.metric_value, self.unit)
        return self


class TelemetryBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observations: list[TelemetryObservationRequest] = Field(min_length=1, max_length=500)


class PrometheusScrapeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exposition: str = Field(min_length=1, max_length=1_000_000)
    collection_interval_seconds: float = Field(gt=0, le=86400, allow_inf_nan=False)


class IncidentFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prediction_id: int | None = Field(default=None, gt=0)
    classification: Literal["true_positive", "false_positive", "missed_incident", "uncertain", "under_investigation"]
    reviewer_id: str | None = Field(default=None, min_length=1, max_length=120)
    incident_reference: str | None = Field(default=None, max_length=160)
    incident_occurred_at: datetime | None = None
    supporting_evidence: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9._:-]+$")

    @model_validator(mode="after")
    def validate_feedback_reference(self) -> "IncidentFeedbackRequest":
        if self.classification == "missed_incident" and not self.incident_reference:
            raise ValueError("missed_incident feedback requires incident_reference")
        if self.prediction_id is None and not self.incident_reference:
            raise ValueError("feedback requires prediction_id or incident_reference")
        if self.incident_occurred_at is not None and (
            self.incident_occurred_at.tzinfo is None or self.incident_occurred_at.utcoffset() is None
        ):
            raise ValueError("incident_occurred_at must include a timezone")
        return self


class RetentionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = False


class IncidentResponse(BaseModel):
    id: int
    service: str
    severity: str
    status: str
    kind: str
    summary: str
    evidence: dict[str, Any]
    root_cause: str | None
    explanation: str | None
    recommended_action: str | None
    decision: str | None
    approved_by: str | None
    executed_action: str | None
    verification: dict[str, Any] | None
    created_at: str