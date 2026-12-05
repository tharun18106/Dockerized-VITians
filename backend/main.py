import asyncio
import csv
import io
import json
import logging
from math import isfinite
import os
import re
import socket
import time
from uuid import uuid4
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Literal
from urllib.error import URLError
from urllib.request import urlopen

import httpx
import psutil
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from dotenv import load_dotenv
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

try:
    from .adaptive import AdaptiveDriftMonitor, build_normal_observation_profiles, build_reviewed_nonincident_profiles
    from .auth import Principal, require_roles
    from .anomaly import AnomalyDetector
    from .database import Base, SessionLocal, engine, get_session, migrate_schema
    from .rca import correlate_and_investigate
    from .recovery import build_recovery_recommendation, validate_approval_request
    from .retention import prune_expired_telemetry
    from .models import (
        AuditEvent,
        AdaptiveBaselineVersion,
        AdaptiveDriftEvent,
        Incident,
        IncidentFeedback,
        IncidentTelemetryEvidence,
        MetricSample,
        MLPrediction,
        ShadowPrediction,
        TelemetryObservation,
        utc_now,
    )
    from .ml.anomaly_detector import (
        get_evaluation_report,
        get_model_info,
        get_model_status,
        predict_anomaly,
        validate_metrics,
    )
    from .schemas import (
        ApprovalRequest,
        IncidentFeedbackRequest,
        IncidentResponse,
        InvestigationResult,
        PrometheusScrapeRequest,
        RetentionRequest,
        RejectionRequest,
        SimulationRequest,
        TelemetryBatchRequest,
        TelemetryObservationRequest,
    )
    from .telemetry import (
        METRIC_DEFINITIONS,
        incident_event_metrics,
        metric_anomaly_explanation,
        population_stability_index,
        threshold_explanation,
    )
    from .telemetry_adapters import (
        SystemTelemetryAdapter,
        application_observations,
        parse_prometheus_text,
        query_prometheus_observations,
        query_prometheus_targets,
    )
except ImportError:
    from adaptive import AdaptiveDriftMonitor, build_normal_observation_profiles, build_reviewed_nonincident_profiles
    from auth import Principal, require_roles
    from anomaly import AnomalyDetector
    from database import Base, SessionLocal, engine, get_session, migrate_schema
    from rca import correlate_and_investigate
    from recovery import build_recovery_recommendation, validate_approval_request
    from retention import prune_expired_telemetry
    from models import (
        AdaptiveBaselineVersion,
        AdaptiveDriftEvent,
        AuditEvent,
        Incident,
        IncidentFeedback,
        IncidentTelemetryEvidence,
        MetricSample,
        MLPrediction,
        ShadowPrediction,
        TelemetryObservation,
        utc_now,
    )
    from ml.anomaly_detector import (
        get_evaluation_report,
        get_model_info,
        get_model_status,
        predict_anomaly,
        validate_metrics,
    )
    from schemas import (
        ApprovalRequest,
        IncidentFeedbackRequest,
        IncidentResponse,
        InvestigationResult,
        PrometheusScrapeRequest,
        RetentionRequest,
        RejectionRequest,
        SimulationRequest,
        TelemetryBatchRequest,
        TelemetryObservationRequest,
    )
    from telemetry import (
        METRIC_DEFINITIONS,
        incident_event_metrics,
        metric_anomaly_explanation,
        population_stability_index,
        threshold_explanation,
    )
    from telemetry_adapters import (
        SystemTelemetryAdapter,
        application_observations,
        parse_prometheus_text,
        query_prometheus_observations,
        query_prometheus_targets,
    )

import sys
_BACKEND_DIR = str(Path(__file__).resolve().parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from ai.router import router as ai_router
from sentinel.router import router as sentinel_router
from services.router import router as services_router

app = FastAPI(title="Project Sentinel — Autonomous Operations API", version="0.2.0")
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("sentinel.control")
Base.metadata.create_all(bind=engine)
migrate_schema()
adaptive_drift_monitor = AdaptiveDriftMonitor()

ORDER_API_URL = os.getenv("ORDER_API_URL", "http://127.0.0.1:8001")
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "")
PROMETHEUS_COLLECTION_STATE_LOCK = Lock()
PROMETHEUS_COLLECTION_STATE: dict[str, Any] = {
    "attempts": 0,
    "failures": 0,
    "last_attempt_at": None,
    "last_success_at": None,
    "last_failure_at": None,
    "last_error_type": None,
    "last_result": None,
    "targets": [],
    "target_status_error": None,
}
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://127.0.0.1:5173")
LOCAL_TEST_MODE = os.getenv("SENTINEL_LOCAL_TEST_MODE", "false").lower() == "true"
AUTHORIZED_CONTAINER = os.getenv("AUTHORIZED_ORDER_CONTAINER", "sentinel-order-api")
MIN_BASELINE_SAMPLES = int(os.getenv("ANOMALY_MIN_SAMPLES", "30"))
CONTAMINATION = float(os.getenv("ANOMALY_CONTAMINATION", "0.05"))
detector = AnomalyDetector(MIN_BASELINE_SAMPLES, CONTAMINATION)
system_telemetry_adapter = SystemTelemetryAdapter()
with SessionLocal() as baseline_session:
    baseline_rows = baseline_session.scalars(
        select(MetricSample)
        .where(MetricSample.anomaly.is_(False))
        .where(MetricSample.order_metrics_available.is_(True))
        .order_by(MetricSample.timestamp.desc())
        .limit(MIN_BASELINE_SAMPLES)
    ).all()
    detector.seed_baseline(
        [
            {
                "cpu_percent": row.cpu_percent,
                "memory_percent": row.memory_percent,
                "api_latency_ms": row.api_latency_ms,
                "error_rate": row.error_rate,
                "request_rate": row.request_rate,
                "active_connections": row.active_connections,
                "restart_count": row.restart_count,
            }
            for row in reversed(baseline_rows)
        ]
    )

PROMETHEUS_LABELS = ("service_id", "host_id", "scope")
metric_cpu = Gauge("sentinel_cpu_utilization_percent", "Observed CPU utilization percentage", PROMETHEUS_LABELS)
metric_memory = Gauge("sentinel_memory_utilization_percent", "Observed memory utilization percentage", PROMETHEUS_LABELS)
metric_latency = Gauge("sentinel_api_latency_ms", "Observed Order API average latency in milliseconds", PROMETHEUS_LABELS)
metric_p95_latency = Gauge("sentinel_api_p95_latency_ms", "Observed Order API P95 latency in milliseconds", PROMETHEUS_LABELS)
metric_4xx_errors = Gauge("sentinel_http_4xx_rate_percent", "Observed Order API HTTP 4xx rate percentage", PROMETHEUS_LABELS)
metric_errors = Gauge("sentinel_http_5xx_rate_percent", "Observed Order API HTTP 5xx rate percentage", PROMETHEUS_LABELS)
metric_requests = Gauge("sentinel_request_rate_per_second", "Observed Order API request rate", PROMETHEUS_LABELS)
metric_restarts = Gauge("sentinel_order_api_restart_count", "Observed Order API container restart count", PROMETHEUS_LABELS)
metric_disk = Gauge("sentinel_disk_utilization_percent", "Observed disk utilization percentage", PROMETHEUS_LABELS)
metric_disk_read = Gauge("sentinel_disk_read_bytes_per_second", "Observed disk read throughput", PROMETHEUS_LABELS)
metric_disk_write = Gauge("sentinel_disk_write_bytes_per_second", "Observed disk write throughput", PROMETHEUS_LABELS)
metric_network_receive = Gauge("sentinel_network_receive_bytes_per_second", "Observed network ingress throughput", PROMETHEUS_LABELS)
metric_network_transmit = Gauge("sentinel_network_transmit_bytes_per_second", "Observed network egress throughput", PROMETHEUS_LABELS)
metric_availability = Gauge("sentinel_service_availability_ratio", "Observed service availability ratio", PROMETHEUS_LABELS)
telemetry_prometheus_gauges = {
    "cpu_utilization": metric_cpu,
    "memory_utilization": metric_memory,
    "disk_utilization": metric_disk,
    "disk_read_bytes_per_second": metric_disk_read,
    "disk_write_bytes_per_second": metric_disk_write,
    "network_receive_bytes_per_second": metric_network_receive,
    "network_transmit_bytes_per_second": metric_network_transmit,
    "api_response_latency_ms": metric_latency,
    "api_p95_latency_ms": metric_p95_latency,
    "http_4xx_rate": metric_4xx_errors,
    "http_error_rate": metric_errors,
    "request_rate": metric_requests,
    "service_availability": metric_availability,
}

def _poll_prometheus_once() -> dict[str, Any]:
    if not PROMETHEUS_URL:
        raise RuntimeError("PROMETHEUS_URL is not configured")
    started_at = utc_now()
    with PROMETHEUS_COLLECTION_STATE_LOCK:
        PROMETHEUS_COLLECTION_STATE["attempts"] += 1
        PROMETHEUS_COLLECTION_STATE["last_attempt_at"] = started_at
    interval = float(os.getenv("SENTINEL_PROMETHEUS_COLLECTION_INTERVAL_SECONDS", "30"))
    records = query_prometheus_observations(PROMETHEUS_URL, interval)
    observations = [TelemetryObservationRequest.model_validate(item) for item in records]
    with SessionLocal() as session:
        result = _ingest_telemetry(observations, session) if observations else {
            "accepted": 0,
            "duplicates": 0,
            "delayed": 0,
            "missing": 0,
        }
    try:
        targets = query_prometheus_targets(PROMETHEUS_URL)
        target_status_error = None
    except (httpx.HTTPError, ValueError, TypeError) as error:
        targets = []
        target_status_error = type(error).__name__
    collection_result = {
        **result,
        "queried": len(records),
        "collected_at": _iso(utc_now()),
    }
    with PROMETHEUS_COLLECTION_STATE_LOCK:
        PROMETHEUS_COLLECTION_STATE["last_success_at"] = utc_now()
        PROMETHEUS_COLLECTION_STATE["last_error_type"] = None
        PROMETHEUS_COLLECTION_STATE["last_result"] = collection_result
        PROMETHEUS_COLLECTION_STATE["targets"] = targets
        PROMETHEUS_COLLECTION_STATE["target_status_error"] = target_status_error
    return result


async def _prometheus_poll_loop(interval: float) -> None:
    while True:
        try:
            result = await asyncio.to_thread(_poll_prometheus_once)
            logger.info(
                "prometheus_collection completed accepted=%s duplicates=%s",
                result.get("accepted", 0),
                result.get("duplicates", 0),
            )
        except Exception as error:
            with PROMETHEUS_COLLECTION_STATE_LOCK:
                PROMETHEUS_COLLECTION_STATE["failures"] += 1
                PROMETHEUS_COLLECTION_STATE["last_failure_at"] = utc_now()
                PROMETHEUS_COLLECTION_STATE["last_error_type"] = type(error).__name__
                failures = PROMETHEUS_COLLECTION_STATE["failures"]
            logger.warning(
                "prometheus_collection failed timestamp=%s failure_count=%s error_type=%s",
                _iso(utc_now()),
                failures,
                type(error).__name__,
            )
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_: FastAPI):
    interval = float(os.getenv("SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS", "0"))
    task = asyncio.create_task(_prometheus_poll_loop(interval)) if interval > 0 else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Sentinel AI Control API", version="1.0.0", lifespan=lifespan)
frontend_origin = os.getenv("FRONTEND_URL", "http://localhost:5173")
cors_origins = {
    origin.strip()
    for origin in os.getenv(
        "SENTINEL_CORS_ORIGINS",
        f"{frontend_origin},http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
}
if "*" in cors_origins:
    raise RuntimeError("SENTINEL_CORS_ORIGINS must list explicit origins and cannot include '*'.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)
logger.info("Configured CORS allowed origins: %s", sorted(cors_origins))

app.include_router(services_router)
app.include_router(sentinel_router)
app.include_router(ai_router)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class AnalyzeRequest(BaseModel):
    input: str = ""
    context: dict[str, Any] = {}


class AnalyzeResponse(BaseModel):
    summary: str
    recommendations: list[str]
    metadata: dict[str, Any] = Field(default_factory=dict)


@app.get("/")
def root() -> dict[str, Any]:
    """Return service status and API documentation links."""
    return {
        "status": "ok",
        "service": "project-sentinel-backend",
        "docs_url": "/docs",
        "health_url": "/health",
    }


@app.get("/health")
def health() -> dict[str, Any]:
    """Return service status, CORS readiness, and env key status."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    ai_key_loaded = bool(api_key and api_key != "your_gemini_api_key_here")
    return {
        "status": "ok",
        "service": "project-sentinel-backend",
        "ai_key_loaded": ai_key_loaded,
        "cloud_provider": os.getenv("CLOUD_PROVIDER", "unset"),
        "cloud_project": os.getenv("CLOUD_PROJECT_ID", "unset"),
    }


@app.post("/api/analyze", response_model=AnalyzeResponse)
def analyze(payload: AnalyzeRequest) -> AnalyzeResponse:
    """Quick diagnostic endpoint."""
    preview = payload.input.strip()[:120]
    return AnalyzeResponse(
        summary=f"Sentinel received diagnostic query ({len(payload.input)} chars): {preview}",
        recommendations=[
            "Use POST /sentinel/scan to run full anomaly detection & AI RCA.",
            "Use POST /services/chaos to simulate a live cloud failure.",
        ],
        metadata={"source": "project-sentinel", "context_keys": list(payload.context.keys())},
    )


def _telemetry_payload(observation: TelemetryObservation) -> dict[str, Any]:
    return {
        "id": observation.id,
        "service_id": observation.service_id,
        "host_id": observation.host_id,
        "scope": observation.scope,
        "metric_name": observation.metric_name,
        "metric_value": observation.metric_value,
        "unit": observation.unit,
        "timestamp": _iso(observation.timestamp),
        "data_source": observation.data_source,
        "collection_interval_seconds": observation.collection_interval_seconds,
        "observation_status": observation.observation_status,
        "ingested_at": _iso(observation.ingested_at),
    }


def _shadow_payload(prediction: ShadowPrediction, observation: TelemetryObservation) -> dict[str, Any]:
    return {
        "id": prediction.id,
        "observation": _telemetry_payload(observation),
        "created_at": _iso(prediction.created_at),
        "detector_name": prediction.detector_name,
        "model_version": prediction.model_version,
        "detector_decision": prediction.detector_decision,
        "anomaly_score": prediction.anomaly_score,
        "explanation": prediction.explanation,
    }


def _utc_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _incident_payload(incident: Incident) -> dict[str, Any]:
    return {
        "id": incident.id,
        "service": incident.service,
        "severity": incident.severity,
        "status": incident.status,
        "kind": incident.kind,
        "summary": incident.summary,
        "evidence": incident.evidence or {},
        "root_cause": incident.root_cause,
        "explanation": incident.explanation,
        "recommended_action": incident.recommended_action,
        "decision": incident.decision,
        "approved_by": incident.approved_by,
        "executed_action": incident.executed_action,
        "verification": incident.verification,
        "telemetry_observation_ids": [
            link.observation_id for link in incident.telemetry_evidence
        ],
        "created_at": _iso(incident.created_at),
    }


def _audit(
    session: Session,
    action: str,
    actor: str = "sentinel-system",
    incident_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(AuditEvent(incident_id=incident_id, actor=actor, action=action, details=details or {}))


def _link_telemetry_evidence(
    session: Session,
    incident: Incident,
    evidence: dict[str, Any],
) -> None:
    observation_ids = {
        item.get("observation_id")
        for item in evidence.get("observations", [])
        if isinstance(item, dict)
        and isinstance(item.get("observation_id"), int)
    }
    if not observation_ids:
        return
    linked_ids = set(
        session.scalars(
            select(IncidentTelemetryEvidence.observation_id).where(
                IncidentTelemetryEvidence.incident_id == incident.id,
                IncidentTelemetryEvidence.observation_id.in_(observation_ids),
            )
        ).all()
    )
    session.add_all(
        IncidentTelemetryEvidence(incident_id=incident.id, observation_id=observation_id)
        for observation_id in observation_ids - linked_ids
    )


def _investigate_with_observed_evidence(session: Session, incident: Incident) -> None:
    evidence = dict(incident.evidence or {})
    reasons = (evidence.get("detector") or {}).get("threshold_reasons", [])
    if incident.kind == "correlated_telemetry":
        root_cause = None
        explanation = "Correlated metric threshold exceedances were recorded in shadow telemetry. This is an alert, not a confirmed failure or root-cause determination."
    elif incident.kind == "api_failure":
        root_cause = "The Order API is returning server errors during the observed request window."
        explanation = f"The measured HTTP 5xx rate is {evidence.get('error_rate', 0):.1f}%. Inspect observed API logs and database health."
    elif incident.kind == "high_latency":
        root_cause = "The Order API response path is slower than its configured threshold."
        explanation = f"Observed average latency reached {evidence.get('api_latency_ms', 0):.0f} ms; inspect the recorded service and dependency evidence."
    elif incident.service == "database":
        root_cause = "The Order API health endpoint reports its database dependency as unavailable."
        explanation = "Observed database health is unavailable; inspect database availability and connection evidence."
    elif reasons:
        root_cause = "One or more observed resource or service metrics crossed configured safety thresholds."
        explanation = "The threshold evidence indicates an abnormal condition, but does not independently establish its cause."
    else:
        root_cause = "Isolation Forest classified the observed metric vector as unusual."
        explanation = "This is a statistical anomaly, not a root-cause determination; compare the stored metrics with logs and dependency health."

    evidence["investigation_source"] = "deterministic"
    evidence["confidence_label"] = "not calibrated"
    evidence["supporting_evidence"] = [
        f"CPU: {evidence.get('cpu_percent', 'unavailable')}%",
        f"Memory: {evidence.get('memory_percent', 'unavailable')}%",
        f"API latency: {evidence.get('api_latency_ms', 'unavailable')} ms",
        f"HTTP 5xx rate: {evidence.get('error_rate', 'unavailable')}%",
        *(reasons or ["See the stored detector result and timestamped service observations."]),
    ]
    incident.evidence = evidence
    incident.root_cause = root_cause
    incident.explanation = explanation
    incident.recommended_action = "restart_authorized_test_container" if incident.service == "order-api" else "inspect_logs"
    if incident.status == "active":
        incident.status = "investigating"
    _audit(
        session,
        "investigation_completed",
        incident_id=incident.id,
        details={"source": "deterministic", "automatic": True},
    )


def _open_incident(
    session: Session,
    service: str,
    kind: str,
    severity: str,
    summary: str,
    evidence: dict[str, Any],
) -> Incident:
    active_incidents = session.scalars(
        select(Incident)
        .where(
            Incident.service == service,
            Incident.kind == kind,
            Incident.status.in_(["active", "investigating", "recovery_pending", "recovery_failed", "rejected"]),
        )
        .order_by(Incident.created_at.desc())
    ).all()
    existing = active_incidents[0] if kind != "correlated_telemetry" and active_incidents else None
    if kind == "correlated_telemetry":
        incoming_times = [
            datetime.fromisoformat(item["timestamp"])
            for item in evidence.get("observations", [])
            if item.get("timestamp")
        ]
        correlation_window = float(evidence.get("correlation_window_seconds", 300))
        for incident in active_incidents:
            previous_observations = (incident.evidence or {}).get("observations", [])
            for previous in previous_observations:
                previous_timestamp = previous.get("timestamp")
                if not previous_timestamp:
                    continue
                try:
                    previous_time = datetime.fromisoformat(previous_timestamp)
                except ValueError:
                    continue
                if any(abs((previous_time - incoming_time).total_seconds()) <= correlation_window for incoming_time in incoming_times):
                    existing = incident
                    break
            if existing is not None:
                break
    if existing:
        was_rejected = existing.status == "rejected"
        if kind == "correlated_telemetry":
            prior_evidence = dict(existing.evidence or {})
            prior_observations = prior_evidence.get("observations", [])
            incoming_observations = evidence.get("observations", [])
            combined = {item["observation_id"]: item for item in [*prior_observations, *incoming_observations]}
            evidence["observations"] = list(combined.values())
            existing.evidence = {**prior_evidence, **evidence}
        else:
            existing.evidence = evidence
        existing.summary = summary
        existing.severity = severity
        if kind == "correlated_telemetry":
            _link_telemetry_evidence(session, existing, evidence)
        if kind == "correlated_telemetry" and not was_rejected:
            _audit(
                session,
                "telemetry_alert_correlated",
                incident_id=existing.id,
                details={"service_id": service, "kind": kind, "incoming_evidence": evidence},
            )
        if was_rejected:
            existing.status = "active"
            _investigate_with_observed_evidence(session, existing)
            _audit(session, "incident_reopened", incident_id=existing.id, details={"kind": kind, "evidence": evidence})
        session.commit()
        return existing
    incident = Incident(
        service=service,
        kind=kind,
        severity=severity,
        summary=summary,
        evidence=evidence,
        recommended_action="inspect_logs",
    )
    session.add(incident)
    session.flush()
    if kind == "correlated_telemetry":
        _link_telemetry_evidence(session, incident, evidence)
    _investigate_with_observed_evidence(session, incident)
    _audit(session, "incident_detected", incident_id=incident.id, details={"kind": kind, "evidence": evidence})
    session.commit()
    session.refresh(incident)
    return incident


def _http_json(url: str, timeout: float = 2.0) -> dict[str, Any]:
    with urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _container_observations() -> tuple[float | None, float | None, int | None]:
    try:
        import docker

        container = docker.from_env().containers.get(AUTHORIZED_CONTAINER)
        stats = container.stats(stream=False)
        cpu_delta = stats["cpu_stats"]["cpu_usage"]["total_usage"] - stats["precpu_stats"]["cpu_usage"]["total_usage"]
        system_delta = stats["cpu_stats"].get("system_cpu_usage", 0) - stats["precpu_stats"].get("system_cpu_usage", 0)
        cpu_count = len(stats["cpu_stats"].get("cpu_usage", {}).get("percpu_usage", []) or [0])
        cpu_percent = max(0.0, cpu_delta / system_delta * cpu_count * 100) if system_delta > 0 else None
        memory = stats.get("memory_stats", {})
        usage, limit = memory.get("usage"), memory.get("limit")
        memory_percent = usage / limit * 100 if usage is not None and limit else None
        return cpu_percent, memory_percent, int(container.attrs.get("RestartCount", 0))
    except Exception:
        return None, None, None


def _record_snapshot(session: Session) -> MetricSample:
    probe_started = time.perf_counter()
    probe_latency_ms = 0.0
    probe_status = 0
    try:
        with httpx.Client(timeout=3) as client:
            probe_response = client.get(f"{ORDER_API_URL}/api/orders")
        probe_latency_ms = (time.perf_counter() - probe_started) * 1000
        probe_status = probe_response.status_code
    except Exception:
        probe_latency_ms = (time.perf_counter() - probe_started) * 1000
        probe_status = 599
    try:
        order_metrics = _http_json(f"{ORDER_API_URL}/api/metrics")
        order_metrics_available = all(
            isinstance(order_metrics.get(name), (int, float))
            and not isinstance(order_metrics.get(name), bool)
            and isfinite(float(order_metrics[name]))
            for name in ("api_latency_ms", "error_rate", "request_rate")
        ) and float(order_metrics["request_rate"]) > 0
    except Exception:
        order_metrics = {}
        order_metrics_available = False

    try:
        order_health = _http_json(f"{ORDER_API_URL}/health")
    except Exception:
        order_health = {"status": "unavailable", "database": "unknown"}

    docker_cpu, docker_memory, restart_count = _container_observations()
    telemetry_scope = "order-api-container" if docker_cpu is not None else "host-fallback"
    cpu = docker_cpu if docker_cpu is not None else psutil.cpu_percent(interval=None)
    memory = docker_memory if docker_memory is not None else psutil.virtual_memory().percent
    values: dict[str, float | int | None] = {
        "cpu_percent": cpu,
        "memory_percent": memory,
        "api_latency_ms": (
            max(float(order_metrics["api_latency_ms"]), probe_latency_ms)
            if order_metrics_available
            else None
        ),
        "error_rate": float(order_metrics["error_rate"]) if order_metrics_available else None,
        "request_rate": float(order_metrics["request_rate"]) if order_metrics_available else None,
        "active_connections": order_metrics.get("active_connections") if order_metrics_available else None,
        "restart_count": restart_count,
    }
    detection = detector.assess(values)
    ml_prediction = predict_anomaly(values, data_source="live")
    if ml_prediction["model_anomaly"] and ml_prediction["deployment_eligible"]:
        detection["anomaly"] = True
        detection["method"] = f'{detection["method"]}+cpu_ml'
    detection["ml_prediction"] = ml_prediction
    sample = MetricSample(
        cpu_percent=cpu,
        memory_percent=memory,
        order_metrics_available=order_metrics_available,
        api_latency_ms=float(values["api_latency_ms"] or 0),
        probe_latency_ms=probe_latency_ms,
        probe_status_code=probe_status,
        error_rate=float(values["error_rate"] or 0),
        request_rate=float(values["request_rate"] or 0),
        active_connections=values["active_connections"],
        restart_count=restart_count,
        telemetry_scope=telemetry_scope,
        anomaly=detection["anomaly"],
        anomaly_score=detection["score"],
        ml_model_anomaly=ml_prediction["model_anomaly"],
        ml_anomaly_score=ml_prediction["anomaly_score"],
        ml_model_status=ml_prediction["model_status"],
        detector_status=detection["status"],
        detector_method=detection["method"],
        baseline_samples=detection["baseline_samples"],
    )
    session.add(sample)
    session.flush()
    metric_service_id = "order-api" if telemetry_scope == "order-api-container" else "sentinel-host"
    metric_host_id = os.getenv("SENTINEL_HOST_ID", socket.gethostname())
    container_scope = "container" if telemetry_scope == "order-api-container" else "host"
    metric_cpu.labels(service_id=metric_service_id, host_id=metric_host_id, scope=container_scope).set(cpu)
    metric_memory.labels(service_id=metric_service_id, host_id=metric_host_id, scope=container_scope).set(memory)
    for metric, value in (
        (metric_latency, values["api_latency_ms"]),
        (metric_errors, values["error_rate"]),
        (metric_requests, values["request_rate"]),
    ):
        if value is not None:
            metric.labels(service_id="order-api", host_id=metric_host_id, scope="service").set(float(value))
        else:
            try:
                metric.remove("order-api", metric_host_id, "service")
            except KeyError:
                pass
    if restart_count is not None:
        metric_restarts.labels(service_id="order-api", host_id=metric_host_id, scope="container").set(restart_count)

    evidence = {
        **values,
        "detector": detection,
        "ml_prediction": ml_prediction,
        "telemetry_scope": telemetry_scope,
        "observed_at": _iso(sample.timestamp),
    }
    if detection["anomaly"]:
        reasons = detection["threshold_reasons"] or ["Isolation Forest classified this sample as anomalous"]
        severity = "critical" if values["error_rate"] and values["error_rate"] >= 20 else "warning"
        affected_service = "order-api" if telemetry_scope == "order-api-container" else "host"
        _open_incident(session, affected_service, "metric_anomaly", severity, "; ".join(reasons), evidence)
    if values["error_rate"] is not None and values["error_rate"] >= 5:
        _open_incident(
            session, "order-api", "api_failure",
            "critical" if values["error_rate"] >= 20 else "warning",
            f"Observed HTTP 5xx rate is {values['error_rate']:.1f}% over the recent request window.", evidence,
        )
    if values["api_latency_ms"] is not None and values["api_latency_ms"] >= 1000:
        _open_incident(
            session, "order-api", "high_latency",
            "critical" if values["api_latency_ms"] >= 3000 else "warning",
            f"Observed average Order API latency is {values['api_latency_ms']:.0f} ms.", evidence,
        )
    if order_health.get("database") == "unavailable":
        _open_incident(session, "database", "database_unavailable", "critical", "Order API reports database health as unavailable.", evidence)
    session.commit()
    session.refresh(sample)
    return sample


def _sample_payload(sample: MetricSample) -> dict[str, Any]:
    return {
        "timestamp": _iso(sample.timestamp),
        "cpu_percent": sample.cpu_percent,
        "memory_percent": sample.memory_percent,
        "order_api_metrics_available": sample.order_metrics_available,
        "api_latency_ms": sample.api_latency_ms if sample.order_metrics_available else None,
        "probe_latency_ms": sample.probe_latency_ms,
        "probe_status_code": sample.probe_status_code,
        "error_rate": sample.error_rate if sample.order_metrics_available else None,
        "request_rate": sample.request_rate if sample.order_metrics_available else None,
        "active_connections": sample.active_connections,
        "restart_count": sample.restart_count,
        "anomaly": sample.anomaly,
        "anomaly_score": sample.anomaly_score,
        "ml_model_anomaly": sample.ml_model_anomaly,
        "ml_anomaly_score": sample.ml_anomaly_score,
        "ml_model_status": sample.ml_model_status,
        "detector_status": sample.detector_status,
        "detector_method": sample.detector_method,
        "baseline_samples": sample.baseline_samples,
        "required_baseline_samples": detector.min_samples,
        "telemetry_scope": sample.telemetry_scope,
    }


def _ingest_telemetry(
    payloads: list[TelemetryObservationRequest],
    session: Session,
) -> dict[str, Any]:
    now = utc_now()
    accepted: list[TelemetryObservation] = []
    shadow_predictions: list[ShadowPrediction] = []
    correlation_reasons: dict[int, tuple[float | None, str | None]] = {}
    duplicate_count = 0
    delayed_count = 0
    missing_count = 0

    for payload in payloads:
        timestamp = _utc_datetime(payload.timestamp)
        age_seconds = max(0.0, (now - timestamp).total_seconds())
        is_missing = payload.metric_value is None
        is_delayed = age_seconds > max(60.0, payload.collection_interval_seconds * 2)
        observation_status = "missing" if is_missing else "delayed" if is_delayed else "on_time"
        observation = TelemetryObservation(
            service_id=payload.service_id,
            host_id=payload.host_id,
            scope=payload.scope,
            metric_name=payload.metric_name,
            metric_value=payload.metric_value,
            unit=payload.unit,
            timestamp=timestamp,
            data_source=payload.data_source,
            collection_interval_seconds=payload.collection_interval_seconds,
            observation_status=observation_status,
            ingested_at=now,
        )
        try:
            with session.begin_nested():
                session.add(observation)
                session.flush()
        except IntegrityError:
            duplicate_count += 1
            continue
        drift_signal = adaptive_drift_monitor.observe(
            service_id=observation.service_id,
            host_id=observation.host_id,
            scope=observation.scope,
            metric_name=observation.metric_name,
            unit=observation.unit,
            timestamp=timestamp,
            value=observation.metric_value,
            source=observation.data_source,
            valid=observation_status == "on_time",
        )
        if drift_signal is not None:
            existing_drift = session.scalar(
                select(AdaptiveDriftEvent.id).where(
                    AdaptiveDriftEvent.service_id == drift_signal.service_id,
                    AdaptiveDriftEvent.host_id == drift_signal.host_id,
                    AdaptiveDriftEvent.scope == drift_signal.scope,
                    AdaptiveDriftEvent.metric_name == drift_signal.metric_name,
                    AdaptiveDriftEvent.timestamp == drift_signal.timestamp,
                    AdaptiveDriftEvent.source == drift_signal.source,
                )
            )
            if existing_drift is None:
                latest_baseline_version = session.scalar(
                    select(AdaptiveBaselineVersion.version)
                    .order_by(AdaptiveBaselineVersion.created_at.desc())
                    .limit(1)
                )
                session.add(
                    AdaptiveDriftEvent(
                        service_id=drift_signal.service_id,
                        host_id=drift_signal.host_id,
                        scope=drift_signal.scope,
                        metric_name=drift_signal.metric_name,
                        unit=drift_signal.unit,
                        timestamp=drift_signal.timestamp,
                        detector_name="River ADWIN",
                        detector_version="0.22.0",
                        previous_estimate=drift_signal.previous_estimate,
                        current_estimate=drift_signal.current_estimate,
                        window_width=drift_signal.window_width,
                        source=drift_signal.source,
                        baseline_version=latest_baseline_version,
                    )
                )
                _audit(
                    session,
                    "adaptive_drift_detected",
                    details={
                        "service_id": drift_signal.service_id,
                        "host_id": drift_signal.host_id,
                        "scope": drift_signal.scope,
                        "metric_name": drift_signal.metric_name,
                        "detector": "River ADWIN",
                        "classification": "concept_drift",
                        "baseline_version": latest_baseline_version,
                        "automatic_retraining": False,
                    },
                )
        if observation_status == "on_time":
            telemetry_gauge = telemetry_prometheus_gauges[observation.metric_name].labels(
                service_id=observation.service_id,
                host_id=observation.host_id,
                scope=observation.scope,
            )
            if observation.metric_value is not None:
                telemetry_gauge.set(observation.metric_value)
            else:
                telemetry_prometheus_gauges[observation.metric_name].remove(
                    observation.service_id,
                    observation.host_id,
                    observation.scope,
                )

        prior_values = session.scalars(
            select(TelemetryObservation.metric_value)
            .where(
                TelemetryObservation.service_id == observation.service_id,
                TelemetryObservation.host_id == observation.host_id,
                TelemetryObservation.metric_name == observation.metric_name,
                TelemetryObservation.unit == observation.unit,
                TelemetryObservation.observation_status == "on_time",
                TelemetryObservation.metric_value.is_not(None),
                TelemetryObservation.timestamp < observation.timestamp,
            )
            .order_by(TelemetryObservation.timestamp.desc())
            .limit(60)
        ).all()
        historical_values = [float(value) for value in reversed(prior_values)]
        score, abnormal_reason = metric_anomaly_explanation(
            observation.metric_name,
            observation.metric_value,
            historical_values,
        )
        correlation_reasons[observation.id] = (score, abnormal_reason)

        if is_missing:
            missing_count += 1
            decision = "missing_input"
            detector_name = "none"
            version = "unavailable"
            score = None
            explanation = "Observation was stored as missing; no imputation or prediction was performed."
        elif is_delayed:
            delayed_count += 1
            decision = "suppressed_delayed"
            detector_name = "none"
            version = "unavailable"
            score = None
            explanation = f"Observation arrived {age_seconds:.0f}s late; retained for traceability and excluded from live shadow scoring."
        elif payload.metric_name == "cpu_utilization":
            result = predict_anomaly({"cpu_percent": payload.metric_value}, data_source="live")
            decision = "advisory_anomaly" if result.get("is_anomaly") else "advisory_normal"
            detector_name = result.get("model_name", "IsolationForest")
            version = result.get("model_version", "unknown")
            score = result.get("anomaly_score")
            explanation = result.get("detection_reason", "CPU-only advisory prediction.")
        else:
            decision = (
                "advisory_anomaly"
                if abnormal_reason
                else "advisory_normal"
                if score is not None
                else "detector_warming_up"
            )
            detector_name = f"PerMetricRollingMedianMAD:{payload.metric_name}"
            version = "per-metric-v1"
            explanation = abnormal_reason or (
                f"Per-metric rolling median/MAD score: {score:.2f}."
                if score is not None
                else "Fewer than 20 prior valid samples for this exact service/host/metric/unit; detector is warming up."
            )

        shadow_prediction = ShadowPrediction(
            observation_id=observation.id,
            detector_name=detector_name,
            model_version=version,
            detector_decision=decision,
            anomaly_score=score,
            explanation=explanation,
            source_data={
                "observation_id": observation.id,
                "service_id": observation.service_id,
                "host_id": observation.host_id,
                "scope": observation.scope,
                "metric_name": observation.metric_name,
                "metric_value": observation.metric_value,
                "unit": observation.unit,
                "timestamp": timestamp.isoformat(),
                "data_source": observation.data_source,
                "collection_interval_seconds": observation.collection_interval_seconds,
            },
        )
        session.add(shadow_prediction)
        accepted.append(observation)
        shadow_predictions.append(shadow_prediction)

    session.commit()
    for observation in accepted:
        _, explanation = correlation_reasons[observation.id]
        if explanation is None or observation.observation_status != "on_time":
            continue
        evidence_observation = {
            "observation_id": observation.id,
            "host_id": observation.host_id,
            "metric_name": observation.metric_name,
            "metric_value": observation.metric_value,
            "unit": observation.unit,
            "timestamp": _iso(observation.timestamp),
            "data_source": observation.data_source,
            "threshold_evidence": explanation,
        }
        severity = "critical" if observation.metric_name == "service_availability" or (
            observation.metric_name == "http_error_rate" and (observation.metric_value or 0) >= 20
        ) else "warning"
        _open_incident(
            session,
            observation.service_id,
            "correlated_telemetry",
            severity,
            "Advisory telemetry rule crossed; review correlated service evidence.",
            {
                "host_id": observation.host_id,
                "observations": [evidence_observation],
                "correlation_window_seconds": 300,
                "human_confirmed": False,
                "root_cause_established": False,
            },
        )
    return {
        "accepted": len(accepted),
        "duplicates": duplicate_count,
        "delayed": delayed_count,
        "missing": missing_count,
        "shadow_predictions": [
            _shadow_payload(prediction, observation)
            for prediction, observation in zip(shadow_predictions, accepted, strict=True)
        ],
        "incident_correlation": {
            "candidate_observations": sum(
                correlation_reasons[item.id][1] is not None
                and item.observation_status == "on_time"
                for item in accepted
            ),
            "mode": "advisory; related threshold evidence shares an incident; no root cause asserted",
        },
    }


def _probe(url: str) -> dict[str, Any]:
    try:
        if url.rstrip("/") == FRONTEND_URL.rstrip("/"):
            response = httpx.get(url, timeout=1.5)
            return {
                "status": "healthy" if response.status_code < 400 else "unavailable",
                "detail": f"HTTP {response.status_code}",
            }
        data = _http_json(url, timeout=1.5)
        return {"status": data.get("status", "healthy"), "detail": data}
    except Exception as exc:
        return {"status": "unavailable", "detail": str(exc)[:160]}


def _service_list(session: Session) -> list[dict[str, Any]]:
    frontend = _probe(FRONTEND_URL)
    order_api = _probe(f"{ORDER_API_URL}/health")
    try:
        session.execute(text("SELECT 1"))
        database = {"status": "healthy", "detail": "Database connection check passed"}
    except Exception as exc:
        database = {"status": "unavailable", "detail": str(exc)[:160]}
    if order_api.get("detail", {}).get("database") == "unavailable":
        database = {"status": "critical", "detail": "Order API reports its database dependency unavailable"}
    if order_api["status"] == "degraded":
        order_api["status"] = "critical"
    elif order_api["status"] not in {"healthy", "unavailable"}:
        order_api["status"] = "warning"
    return [
        {"id": "frontend", "name": "Frontend", **frontend},
        {"id": "order-api", "name": "Order API", **order_api},
        {"id": "database", "name": "Database", **database},
    ]


@app.get("/")
def root() -> dict[str, Any]:
    """Return service status and API documentation links."""
    return {
        "status": "ok",
        "service": "project-sentinel-backend",
        "docs_url": "/docs",
        "health_url": "/health",
    }


@app.get("/health")
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "sentinel-control-api", "local_test_mode": LOCAL_TEST_MODE}


@app.get("/api/metrics/current")
def current_metrics(
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    return _sample_payload(_record_snapshot(session))


@app.post("/api/telemetry/observations")
def ingest_telemetry(
    payload: TelemetryBatchRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    return _ingest_telemetry(payload.observations, session)


@app.post("/api/telemetry/prometheus")
def ingest_prometheus(
    payload: PrometheusScrapeRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    try:
        normalized, ignored = parse_prometheus_text(payload.exposition, payload.collection_interval_seconds)
        observations = [TelemetryObservationRequest.model_validate(item) for item in normalized]
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=422, detail=f"Invalid Prometheus exposition: {error}") from error
    result = _ingest_telemetry(observations, session) if observations else {
        "accepted": 0,
        "duplicates": 0,
        "delayed": 0,
        "missing": 0,
        "shadow_predictions": [],
        "incident_correlation": {"candidate_observations": 0, "mode": "advisory"},
    }
    return {**result, "ignored_samples": ignored}


@app.post("/api/telemetry/prometheus/collect")
def collect_prometheus_telemetry(
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    if not PROMETHEUS_URL:
        raise HTTPException(status_code=503, detail="PROMETHEUS_URL is not configured")
    interval = float(os.getenv("SENTINEL_PROMETHEUS_COLLECTION_INTERVAL_SECONDS", "30"))
    try:
        records = query_prometheus_observations(PROMETHEUS_URL, interval)
        observations = [TelemetryObservationRequest.model_validate(item) for item in records]
    except (httpx.HTTPError, ValueError, TypeError) as error:
        raise HTTPException(status_code=502, detail=f"Prometheus collection failed: {type(error).__name__}") from error
    result = _ingest_telemetry(observations, session) if observations else {
        "accepted": 0,
        "duplicates": 0,
        "delayed": 0,
        "missing": 0,
        "shadow_predictions": [],
        "incident_correlation": {"candidate_observations": 0, "mode": "advisory"},
    }
    return result


@app.post("/api/telemetry/collect/system")
def collect_system_telemetry(
    collection_interval_seconds: float = Query(default=10, gt=0, le=86400),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    records = system_telemetry_adapter.collect(collection_interval_seconds=collection_interval_seconds)
    observations = [TelemetryObservationRequest.model_validate(item) for item in records]
    return _ingest_telemetry(observations, session)


@app.post("/api/telemetry/collect/order-api")
def collect_order_api_telemetry(
    collection_interval_seconds: float = Query(default=10, gt=0, le=86400),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    try:
        metrics = _http_json(f"{ORDER_API_URL}/api/metrics")
        health_report = _http_json(f"{ORDER_API_URL}/health")
    except (OSError, URLError, ValueError) as error:
        raise HTTPException(status_code=502, detail=f"Order API telemetry collection failed: {error}") from error
    records = application_observations(
        metrics,
        health_report,
        service_id="order-api",
        host_id=os.getenv("SENTINEL_HOST_ID", socket.gethostname()),
        collection_interval_seconds=collection_interval_seconds,
    )
    observations = [TelemetryObservationRequest.model_validate(item) for item in records]
    return _ingest_telemetry(observations, session)


@app.get("/api/telemetry/shadow")
def shadow_predictions(
    limit: int = Query(default=50, ge=1, le=500),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    rows = session.execute(
        select(ShadowPrediction, TelemetryObservation)
        .join(TelemetryObservation, ShadowPrediction.observation_id == TelemetryObservation.id)
        .order_by(ShadowPrediction.created_at.desc())
        .limit(limit)
    ).all()
    return [_shadow_payload(prediction, observation) for prediction, observation in rows]


@app.get("/api/telemetry/drift")
def telemetry_drift(
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    now = utc_now()
    reference_start = now - timedelta(days=8)
    current_start = now - timedelta(days=1)
    rows = session.scalars(
        select(TelemetryObservation)
        .where(TelemetryObservation.timestamp >= reference_start)
        .order_by(TelemetryObservation.timestamp.desc())
        .limit(50000)
    ).all()
    groups: dict[tuple[str, str], list[TelemetryObservation]] = {}
    for row in rows:
        groups.setdefault((row.service_id, row.metric_name), []).append(row)
    results = []
    for (service_id, metric_name), observations in groups.items():
        historical = [
            row.metric_value
            for row in observations
            if reference_start <= _utc_datetime(row.timestamp) < current_start and row.metric_value is not None
        ]
        recent_rows = [row for row in observations if _utc_datetime(row.timestamp) >= current_start]
        recent = [row.metric_value for row in recent_rows if row.metric_value is not None]
        missing_rate = sum(row.metric_value is None for row in recent_rows) / len(recent_rows) if recent_rows else None
        psi = population_stability_index(historical, recent) if len(historical) >= 30 and len(recent) >= 5 else None
        enough_data = psi is not None
        results.append(
            {
                "service_id": service_id,
                "metric_name": metric_name,
                "unit": METRIC_DEFINITIONS[metric_name].unit,
                "reference_observations": len(historical),
                "current_observations": len(recent_rows),
                "missing_observations": sum(row.metric_value is None for row in recent_rows),
                "current_missing_rate": missing_rate,
                "psi": psi,
                "drift_alert": bool((enough_data and psi is not None and psi >= 0.25) or (missing_rate is not None and missing_rate >= 0.05)),
                "status": "insufficient_data" if not enough_data else "drift_detected" if psi is not None and psi >= 0.25 else "monitoring",
            }
        )
    return {
        "evaluation_window": {"reference": "7 days before the most recent 24h", "current": "most recent 24h"},
        "results": results,
        "automatic_retraining": False,
        "note": "Each metric and service is compared independently; PSI and missingness alerts are advisory and never retrain or replace a model.",
    }


def _adaptive_telemetry_status(session: Session) -> dict[str, Any]:
    now = utc_now()
    latest_valid_timestamp = func.max(
        case(
            (
                (TelemetryObservation.observation_status == "on_time")
                & TelemetryObservation.metric_value.is_not(None),
                TelemetryObservation.timestamp,
            ),
            else_=None,
        )
    ).label("latest_valid_timestamp")
    rows = session.execute(
        select(
            TelemetryObservation.service_id,
            TelemetryObservation.host_id,
            TelemetryObservation.scope,
            TelemetryObservation.metric_name,
            TelemetryObservation.unit,
            TelemetryObservation.data_source,
            func.count().label("sample_count"),
            func.sum(case((TelemetryObservation.metric_value.is_not(None), 1), else_=0)).label("valued_samples"),
            func.sum(case((TelemetryObservation.observation_status == "missing", 1), else_=0)).label("missing_samples"),
            func.sum(case((TelemetryObservation.observation_status == "delayed", 1), else_=0)).label("delayed_samples"),
            func.max(TelemetryObservation.timestamp).label("latest_sample_at"),
            latest_valid_timestamp,
            func.max(TelemetryObservation.collection_interval_seconds).label("collection_interval_seconds"),
        )
        .group_by(
            TelemetryObservation.service_id,
            TelemetryObservation.host_id,
            TelemetryObservation.scope,
            TelemetryObservation.metric_name,
            TelemetryObservation.unit,
            TelemetryObservation.data_source,
        )
        .order_by(TelemetryObservation.service_id, TelemetryObservation.metric_name)
    ).all()
    series = []
    for row in rows:
        latest_at = _utc_datetime(row.latest_sample_at) if row.latest_sample_at else None
        latest_valid_at = _utc_datetime(row.latest_valid_timestamp) if row.latest_valid_timestamp else None
        age_seconds = max(0.0, (now - latest_valid_at).total_seconds()) if latest_valid_at else None
        interval = float(row.collection_interval_seconds)
        limit = max(60.0, interval * 2)
        series.append(
            {
                "service_id": row.service_id,
                "host_id": row.host_id,
                "scope": row.scope,
                "metric_name": row.metric_name,
                "unit": row.unit,
                "data_source": row.data_source,
                "sample_count": int(row.sample_count),
                "valued_samples": int(row.valued_samples or 0),
                "missing_samples": int(row.missing_samples or 0),
                "delayed_samples": int(row.delayed_samples or 0),
                "latest_sample_at": _iso(latest_at),
                "latest_valid_at": _iso(latest_valid_at),
                "age_seconds": age_seconds,
                "freshness_limit_seconds": limit,
                "freshness": (
                    "unavailable"
                    if age_seconds is None
                    else "fresh"
                    if age_seconds <= limit
                    else "stale"
                ),
            }
        )

    with PROMETHEUS_COLLECTION_STATE_LOCK:
        collection = dict(PROMETHEUS_COLLECTION_STATE)
        collection["targets"] = [dict(target) for target in PROMETHEUS_COLLECTION_STATE["targets"]]
    collection["configured"] = bool(PROMETHEUS_URL)
    collection["poll_interval_seconds"] = float(os.getenv("SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS", "0"))
    collection["last_attempt_at"] = _iso(collection["last_attempt_at"])
    collection["last_success_at"] = _iso(collection["last_success_at"])
    collection["last_failure_at"] = _iso(collection["last_failure_at"])
    collection["targets"] = [
        {
            **target,
            "last_scrape_at": _iso(target["last_scrape_at"]),
            "age_seconds": (
                max(0.0, (now - target["last_scrape_at"]).total_seconds())
                if target["last_scrape_at"]
                else None
            ),
        }
        for target in collection["targets"]
    ]
    return {
        "collection": collection,
        "series_count": len(series),
        "fresh_series_count": sum(item["freshness"] == "fresh" for item in series),
        "stale_series_count": sum(item["freshness"] == "stale" for item in series),
        "series": series,
        "scope_invariant": "Baselines and drift streams are isolated by service, host, scope, source, metric, and unit.",
        "missing_values_are_not_zero": True,
    }


@app.get("/api/adaptive/status")
def adaptive_status(
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    feedback_counts = {
        classification: count
        for classification, count in session.execute(
            select(IncidentFeedback.classification, func.count())
            .group_by(IncidentFeedback.classification)
        ).all()
    }
    latest_baseline = session.scalar(
        select(AdaptiveBaselineVersion).order_by(AdaptiveBaselineVersion.created_at.desc()).limit(1)
    )
    latest_drift = session.scalar(
        select(AdaptiveDriftEvent).order_by(AdaptiveDriftEvent.timestamp.desc()).limit(1)
    )
    drift_count = session.scalar(select(func.count()).select_from(AdaptiveDriftEvent)) or 0
    baseline_count = session.scalar(select(func.count()).select_from(AdaptiveBaselineVersion)) or 0
    valid_baseline_observations = session.scalar(
        select(func.count())
        .select_from(TelemetryObservation)
        .outerjoin(ShadowPrediction, ShadowPrediction.observation_id == TelemetryObservation.id)
        .outerjoin(IncidentTelemetryEvidence, IncidentTelemetryEvidence.observation_id == TelemetryObservation.id)
        .where(
            TelemetryObservation.observation_status == "on_time",
            TelemetryObservation.metric_value.is_not(None),
            TelemetryObservation.data_source.in_(("prometheus", "system", "application", "sentinel")),
            IncidentTelemetryEvidence.id.is_(None),
            (ShadowPrediction.id.is_(None)) | (ShadowPrediction.detector_decision != "advisory_anomaly"),
        )
    ) or 0
    reviewed_labels = sum(feedback_counts.values())
    evaluation = get_evaluation_report()
    historical_evaluation = {
        key: evaluation.get(key)
        for key in (
            "evaluation_type",
            "dataset",
            "evaluation_rows",
            "precision",
            "recall",
            "f1_score",
            "false_positive_rate",
            "confusion_matrix",
            "split_method",
        )
    }
    confusion = historical_evaluation.get("confusion_matrix")
    if isinstance(confusion, dict):
        false_negatives = confusion.get("false_negative")
        true_positives = confusion.get("true_positive")
        historical_evaluation["false_negative_rate"] = (
            false_negatives / (false_negatives + true_positives)
            if isinstance(false_negatives, int)
            and isinstance(true_positives, int)
            and false_negatives + true_positives
            else None
        )
    else:
        historical_evaluation["false_negative_rate"] = None
    historical_evaluation["pr_auc"] = None
    historical_evaluation["pr_auc_note"] = "Not present in the preserved baseline evaluation report."
    historical_evaluation["status"] = (
        "historical_previous_evaluation" if evaluation.get("precision") is not None else "not_evaluated"
    )
    return {
        "mode": "shadow_only",
        "current_detector": {
            "status": "active",
            "name": "Existing Sentinel detector and advisory CPU Isolation Forest",
            "operational_decisions_unchanged": True,
        },
        "adaptive_baseline": {
            "status": (
                "unvalidated_candidate_available"
                if latest_baseline and latest_baseline.status == "unvalidated_candidate"
                else "ready_for_candidate"
                if valid_baseline_observations >= 20
                else "insufficient_validated_labels"
            ),
            "active_version": None,
            "candidate_version": latest_baseline.version if latest_baseline and latest_baseline.status == "unvalidated_candidate" else None,
            "latest_version": latest_baseline.version if latest_baseline else None,
            "latest_status": latest_baseline.status if latest_baseline else None,
            "minimum_false_positive_feedback_samples_per_profile": 20,
            "minimum_observations_per_profile": 20,
            "valid_baseline_observations": int(valid_baseline_observations),
            "rolling_window_size": 100,
            "statistics": ["rolling_median", "median_absolute_deviation", "ewma"],
            "ewma_alpha": 0.2,
            "candidate_profiles": len(latest_baseline.profiles) if latest_baseline else 0,
            "persisted_candidate_versions": baseline_count,
            "reviewed_false_positive_feedback": feedback_counts.get("false_positive", 0),
            "workload_profile_status": "explicit_or_unclassified_isolated",
            "automatic_updates": False,
        },
        "drift": {
            "algorithm": "River ADWIN",
            "status": "monitoring" if adaptive_drift_monitor.stream_count else "awaiting_valid_telemetry",
            "active_process_local_streams": adaptive_drift_monitor.stream_count,
            "capacity_drops": adaptive_drift_monitor.capacity_drops,
            "persisted_events": drift_count,
            "latest_event_at": _iso(latest_drift.timestamp) if latest_drift else None,
            "latest_event_scope": latest_drift.scope if latest_drift else None,
            "interprets_drift_as_failure": False,
            "automatic_retraining": False,
            "state_resets_on_process_restart": True,
        },
        "adaptive_random_forest": {
            "status": "disabled_insufficient_labels",
            "human_review_records": reviewed_labels,
            "training_enabled": False,
            "reason": "No candidate is trained or promoted until sufficient verified labels, chronological validation, and an untouched future evaluation are available.",
        },
        "risk_prediction": {
            "status": "unavailable",
            "horizons_minutes": [5, 15, 30],
            "reason": "No validated failure-prediction model or labeled horizon dataset is available.",
        },
        "historical_model_evaluation": historical_evaluation,
        "telemetry_quality": _adaptive_telemetry_status(session),
        "note": "The existing detector remains authoritative. Drift and baseline candidates are advisory and cannot authorize recovery.",
    }


@app.get("/api/adaptive/baselines")
def adaptive_baselines(
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    versions = session.scalars(
        select(AdaptiveBaselineVersion).order_by(AdaptiveBaselineVersion.created_at.desc()).limit(limit)
    ).all()
    return [
        {
            "version": row.version,
            "method": row.method,
            "sample_count": row.sample_count,
            "profiles": row.profiles,
            "source_feedback_count": len(row.source_feedback_ids),
            "status": row.status,
            "created_at": _iso(row.created_at),
        }
        for row in versions
    ]


@app.get("/api/adaptive/drift-events")
def adaptive_drift_events(
    limit: int = Query(default=50, ge=1, le=500),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    events = session.scalars(
        select(AdaptiveDriftEvent).order_by(AdaptiveDriftEvent.timestamp.desc()).limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "service_id": row.service_id,
            "host_id": row.host_id,
            "scope": row.scope,
            "metric_name": row.metric_name,
            "unit": row.unit,
            "timestamp": _iso(row.timestamp),
            "detector": row.detector_name,
            "detector_version": row.detector_version,
            "previous_estimate": row.previous_estimate,
            "current_estimate": row.current_estimate,
            "window_width": row.window_width,
            "source": row.source,
            "status": row.status,
            "classification": "concept_drift",
            "baseline_version": row.baseline_version,
            "automatic_retraining": False,
        }
        for row in events
    ]


@app.post("/api/adaptive/baselines/candidates")
def create_adaptive_baseline_candidate(
    source_mode: Literal["reviewed_false_positives", "verified_normal"] = Query(default="reviewed_false_positives"),
    workload_profile: str = Query(default="unclassified", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$"),
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    if source_mode == "verified_normal":
        obs_rows = session.execute(
            select(
                TelemetryObservation.id,
                TelemetryObservation.service_id,
                TelemetryObservation.host_id,
                TelemetryObservation.scope,
                TelemetryObservation.metric_name,
                TelemetryObservation.unit,
                TelemetryObservation.data_source,
                TelemetryObservation.metric_value,
                TelemetryObservation.timestamp,
                TelemetryObservation.collection_interval_seconds,
            )
            .outerjoin(ShadowPrediction, ShadowPrediction.observation_id == TelemetryObservation.id)
            .outerjoin(IncidentTelemetryEvidence, IncidentTelemetryEvidence.observation_id == TelemetryObservation.id)
            .where(
                TelemetryObservation.observation_status == "on_time",
                TelemetryObservation.metric_value.is_not(None),
                TelemetryObservation.data_source.in_(("prometheus", "system", "application", "sentinel")),
                IncidentTelemetryEvidence.id.is_(None),
                (ShadowPrediction.id.is_(None)) | (ShadowPrediction.detector_decision != "advisory_anomaly"),
            )
            .order_by(TelemetryObservation.timestamp.desc(), TelemetryObservation.id.desc())
            .limit(5000)
        ).all()
        normal_examples = [
            {
                "observation_id": obs_id,
                "service_id": service_id,
                "host_id": host_id,
                "scope": scope,
                "metric_name": metric_name,
                "unit": unit,
                "data_source": data_source,
                "value": metric_value,
                "timestamp": _utc_datetime(timestamp),
                "observation_status": "on_time",
                "collection_interval_seconds": collection_interval_seconds,
                "workload_profile": workload_profile,
            }
            for (
                obs_id,
                service_id,
                host_id,
                scope,
                metric_name,
                unit,
                data_source,
                metric_value,
                timestamp,
                collection_interval_seconds,
            ) in obs_rows
        ]
        profiles, source_ids = build_normal_observation_profiles(normal_examples)
        if not profiles:
            return {
                "status": "insufficient_normal_observations",
                "candidate_created": False,
                "minimum_samples_per_profile": 20,
                "available_normal_observations": len(normal_examples),
                "profiles": {},
            }
        version_id = uuid4().hex
        candidate = AdaptiveBaselineVersion(
            version=f"adaptive-baseline-{version_id}",
            method="verified-normal rolling median/MAD/EWMA profile",
            sample_count=len(source_ids),
            profiles=profiles,
            source_feedback_ids=[],
            status="unvalidated_candidate",
        )
        session.add(candidate)
        session.flush()
        _audit(
            session,
            "adaptive_baseline_candidate_created",
            actor=principal.subject,
            details={
                "baseline_version": candidate.version,
                "source_mode": source_mode,
                "workload_profile": workload_profile,
                "sample_count": candidate.sample_count,
                "profile_count": len(profiles),
                "activated": False,
            },
        )
        session.commit()
        return {
            "status": candidate.status,
            "candidate_created": True,
            "version": candidate.version,
            "sample_count": candidate.sample_count,
            "profiles": candidate.profiles,
            "activated": False,
            "note": "Candidate uses only verified normal on-time observations. It has not been evaluated or promoted.",
        }

    rows = session.execute(
        select(
            IncidentFeedback.id,
            IncidentFeedback.classification,
            TelemetryObservation.service_id,
            TelemetryObservation.host_id,
            TelemetryObservation.scope,
            TelemetryObservation.metric_name,
            TelemetryObservation.unit,
            TelemetryObservation.data_source,
            TelemetryObservation.metric_value,
            TelemetryObservation.timestamp,
            TelemetryObservation.collection_interval_seconds,
        )
        .join(ShadowPrediction, IncidentFeedback.prediction_id == ShadowPrediction.id)
        .join(TelemetryObservation, ShadowPrediction.observation_id == TelemetryObservation.id)
        .where(
            IncidentFeedback.classification == "false_positive",
            TelemetryObservation.observation_status == "on_time",
            TelemetryObservation.metric_value.is_not(None),
            TelemetryObservation.data_source.in_(("prometheus", "system", "application", "sentinel")),
        )
        .order_by(IncidentFeedback.reviewed_at, IncidentFeedback.id)
    ).all()
    examples = [
        {
            "feedback_id": feedback_id,
            "classification": classification,
            "service_id": service_id,
            "host_id": host_id,
            "scope": scope,
            "metric_name": metric_name,
            "unit": unit,
            "data_source": data_source,
            "value": metric_value,
            "timestamp": _utc_datetime(timestamp),
            "observation_status": "on_time",
            "collection_interval_seconds": collection_interval_seconds,
            "workload_profile": "unclassified",
        }
        for (
            feedback_id,
            classification,
            service_id,
            host_id,
            scope,
            metric_name,
            unit,
            data_source,
            metric_value,
            timestamp,
            collection_interval_seconds,
        ) in rows
    ]
    profiles, feedback_ids = build_reviewed_nonincident_profiles(examples)
    if not profiles:
        return {
            "status": "insufficient_validated_labels",
            "candidate_created": False,
            "minimum_samples_per_profile": 20,
            "available_human_reviewed_false_positive_examples": len(examples),
            "profiles": {},
        }

    version_id = uuid4().hex
    candidate = AdaptiveBaselineVersion(
        version=f"adaptive-baseline-{version_id}",
        method="human-reviewed rolling median/MAD/EWMA profile",
        sample_count=len(feedback_ids),
        profiles=profiles,
        source_feedback_ids=feedback_ids,
        status="unvalidated_candidate",
    )
    session.add(candidate)
    session.flush()
    _audit(
        session,
        "adaptive_baseline_candidate_created",
        actor=principal.subject,
        details={
            "baseline_version": candidate.version,
            "sample_count": candidate.sample_count,
            "profile_count": len(profiles),
            "activated": False,
        },
    )
    session.commit()
    return {
        "status": candidate.status,
        "candidate_created": True,
        "version": candidate.version,
        "sample_count": candidate.sample_count,
        "profiles": candidate.profiles,
        "activated": False,
        "note": "Candidate uses only human-reviewed false-positive samples. It has not been evaluated or promoted.",
    }


@app.post("/api/adaptive/baselines/{version}/reject")
def reject_adaptive_baseline_candidate(
    version: str,
    payload: RejectionRequest,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    candidate = session.scalar(
        select(AdaptiveBaselineVersion).where(AdaptiveBaselineVersion.version == version)
    )
    if candidate is None:
        raise HTTPException(status_code=404, detail="Baseline candidate version not found")
    if candidate.status == "rejected":
        raise HTTPException(status_code=409, detail="Baseline candidate has already been rejected")
    candidate.status = "rejected"
    _audit(
        session,
        "adaptive_baseline_candidate_rejected",
        actor=principal.subject,
        details={"baseline_version": candidate.version, "reason": payload.reason, "activated": False},
    )
    session.commit()
    return {
        "version": candidate.version,
        "status": candidate.status,
        "activated": False,
        "reason": payload.reason,
    }


@app.post("/api/adaptive/baselines/{version}/rollback")
def rollback_adaptive_baseline_candidate(
    version: str,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    candidate = session.scalar(
        select(AdaptiveBaselineVersion).where(AdaptiveBaselineVersion.version == version)
    )
    if candidate is None:
        raise HTTPException(status_code=404, detail="Baseline version not found")
    previous_status = candidate.status
    candidate.status = "rolled_back"
    _audit(
        session,
        "adaptive_baseline_rolled_back",
        actor=principal.subject,
        details={
            "baseline_version": candidate.version,
            "previous_status": previous_status,
            "activated": False,
        },
    )
    session.commit()
    return {
        "version": candidate.version,
        "previous_status": previous_status,
        "status": candidate.status,
        "active_version": None,
        "activated": False,
    }


@app.post("/api/feedback")
def submit_incident_feedback(
    payload: IncidentFeedbackRequest,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    existing = session.scalar(
        select(IncidentFeedback).where(IncidentFeedback.idempotency_key == payload.idempotency_key)
    )
    if existing:
        raise HTTPException(status_code=409, detail="This feedback idempotency key has already been used")
    prediction = None
    observation = None
    if payload.prediction_id is not None:
        prediction = session.get(ShadowPrediction, payload.prediction_id)
        if prediction is None:
            raise HTTPException(status_code=404, detail="Shadow prediction not found")
        duplicate = session.scalar(
            select(IncidentFeedback).where(IncidentFeedback.prediction_id == payload.prediction_id)
        )
        if duplicate:
            raise HTTPException(status_code=409, detail="This prediction already has a human feedback record")
        observation = session.get(TelemetryObservation, prediction.observation_id)
    original = None
    if prediction and observation:
        original = {
            "prediction_id": prediction.id,
            "detector_name": prediction.detector_name,
            "model_version": prediction.model_version,
            "detector_decision": prediction.detector_decision,
            "anomaly_score": prediction.anomaly_score,
            "explanation": prediction.explanation,
            "source_data": prediction.source_data,
        }
    feedback = IncidentFeedback(
        prediction_id=payload.prediction_id,
        classification=payload.classification,
        reviewer_id=principal.subject,
        incident_reference=payload.incident_reference,
        incident_occurred_at=_utc_datetime(payload.incident_occurred_at) if payload.incident_occurred_at else None,
        supporting_evidence=payload.supporting_evidence,
        original_prediction=original,
        idempotency_key=payload.idempotency_key,
    )
    try:
        with session.begin_nested():
            session.add(feedback)
            session.flush()
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail="Feedback already exists for this prediction or idempotency key") from error
    _audit(
        session,
        "shadow_feedback_submitted",
        actor=principal.subject,
        details={
            "feedback_id": feedback.id,
            "prediction_id": feedback.prediction_id,
            "classification": feedback.classification,
            "incident_reference": feedback.incident_reference,
            "reviewer_identity_source": "validated OIDC token subject",
        },
    )
    session.commit()
    return {
        "id": feedback.id,
        "prediction_id": feedback.prediction_id,
        "classification": feedback.classification,
        "reviewer_id": feedback.reviewer_id,
        "reviewed_at": _iso(feedback.reviewed_at),
        "incident_reference": feedback.incident_reference,
        "supporting_evidence": feedback.supporting_evidence,
        "original_prediction": feedback.original_prediction,
        "training_eligible": False,
    }


@app.get("/api/feedback")
def list_incident_feedback(
    limit: int = Query(default=100, ge=1, le=1000),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    rows = session.scalars(select(IncidentFeedback).order_by(IncidentFeedback.reviewed_at.desc()).limit(limit)).all()
    return [
        {
            "id": row.id,
            "prediction_id": row.prediction_id,
            "classification": row.classification,
            "reviewer_id": row.reviewer_id,
            "reviewed_at": _iso(row.reviewed_at),
            "incident_reference": row.incident_reference,
            "incident_occurred_at": _iso(row.incident_occurred_at),
            "supporting_evidence": row.supporting_evidence,
            "original_prediction": row.original_prediction,
            "training_eligible": False,
        }
        for row in rows
    ]


@app.get("/api/feedback/export")
def export_feedback_dataset(
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("viewer")),
) -> StreamingResponse:
    rows = list_incident_feedback(1000, session, principal)
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "id",
            "prediction_id",
            "classification",
            "reviewer_id",
            "reviewed_at",
            "incident_reference",
            "incident_occurred_at",
            "supporting_evidence",
            "original_prediction",
            "training_eligible",
        ],
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                **row,
                "supporting_evidence": json.dumps(row["supporting_evidence"], sort_keys=True),
                "original_prediction": json.dumps(row["original_prediction"], sort_keys=True),
            }
        )
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="sentinel-feedback.csv"'},
    )


@app.post("/api/admin/retention/prune")
def admin_prune_expired_telemetry(
    payload: RetentionRequest,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("administrator")),
) -> dict[str, Any]:
    try:
        retention_days = int(os.getenv("SENTINEL_TELEMETRY_RETENTION_DAYS", "0"))
    except ValueError as error:
        raise HTTPException(status_code=503, detail="Telemetry retention policy is misconfigured") from error
    if retention_days < 30:
        raise HTTPException(
            status_code=503,
            detail="Set SENTINEL_TELEMETRY_RETENTION_DAYS to at least 30 before running retention",
        )
    try:
        return prune_expired_telemetry(session, retention_days, principal.subject, payload.confirm)
    except ValueError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/evaluation/events")
def event_evaluation(
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    feedback_rows = session.execute(
        select(
            IncidentFeedback.classification,
            IncidentFeedback.reviewed_at,
            IncidentFeedback.incident_occurred_at,
            TelemetryObservation.timestamp,
            TelemetryObservation.service_id,
        )
        .outerjoin(ShadowPrediction, IncidentFeedback.prediction_id == ShadowPrediction.id)
        .outerjoin(TelemetryObservation, ShadowPrediction.observation_id == TelemetryObservation.id)
        .order_by(IncidentFeedback.reviewed_at)
    ).all()
    event_feedback = [
        {
            "classification": classification,
            "reviewed_at": _utc_datetime(reviewed_at),
            "incident_occurred_at": _utc_datetime(incident_occurred_at) if incident_occurred_at else None,
            "prediction_timestamp": _utc_datetime(prediction_timestamp) if prediction_timestamp else None,
            "service_id": service_id,
        }
        for classification, reviewed_at, incident_occurred_at, prediction_timestamp, service_id in feedback_rows
    ]
    exposures = session.execute(
        select(
            TelemetryObservation.service_id,
            func.min(TelemetryObservation.timestamp),
            func.max(TelemetryObservation.timestamp),
        ).group_by(TelemetryObservation.service_id)
    ).all()
    exposure_days: dict[str, int] = {}
    for service_id, first, last in exposures:
        first_utc, last_utc = _utc_datetime(first), _utc_datetime(last)
        exposure_days[service_id] = max(1, (last_utc.date() - first_utc.date()).days + 1)

    flagged = session.execute(
        select(ShadowPrediction, TelemetryObservation)
        .join(TelemetryObservation, ShadowPrediction.observation_id == TelemetryObservation.id)
        .where(ShadowPrediction.detector_decision == "advisory_anomaly")
        .order_by(TelemetryObservation.timestamp)
        .limit(50000)
    ).all()
    latest_by_key: dict[tuple[str, str, str], datetime] = {}
    duplicate_alerts = 0
    for prediction, observation in flagged:
        key = (observation.service_id, observation.host_id, observation.metric_name)
        timestamp = _utc_datetime(observation.timestamp)
        previous_time = latest_by_key.get(key)
        if previous_time is not None and (timestamp - previous_time).total_seconds() <= 300:
            duplicate_alerts += 1
        else:
            latest_by_key[key] = timestamp
    return incident_event_metrics(event_feedback, duplicate_alerts, exposure_days)


@app.get("/api/metrics/history")
def metric_history(
    limit: int = Query(default=120, ge=1, le=1000),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    rows = session.scalars(select(MetricSample).order_by(MetricSample.timestamp.desc()).limit(limit)).all()
    return [_sample_payload(row) for row in reversed(rows)]


@app.get("/api/services")
def services(
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    return _service_list(session)


@app.get("/api/incidents", response_model=list[IncidentResponse])
def incidents(
    severity: str | None = None,
    status: str | None = None,
    service: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    query = select(Incident).order_by(Incident.created_at.desc()).limit(limit)
    if severity:
        query = query.where(Incident.severity == severity)
    if status:
        query = query.where(Incident.status == status)
    if service:
        query = query.where(Incident.service == service)
    return [_incident_payload(row) for row in session.scalars(query).all()]


@app.get("/api/incidents/{incident_id}", response_model=IncidentResponse)
def incident_detail(
    incident_id: int,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    incident = session.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    return _incident_payload(incident)


@app.get("/api/incidents/{incident_id}/recovery-recommendation")
def recovery_recommendation(
    incident_id: int,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    incident = session.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    return build_recovery_recommendation(_incident_payload(incident))


@app.post("/api/incidents/{incident_id}/investigate", response_model=InvestigationResult)
async def investigate(
    incident_id: int,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> InvestigationResult:
    incident = session.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    evidence = dict(incident.evidence or {})
    try:
        logs = _http_json(f"{ORDER_API_URL}/logs?limit=30")
    except Exception:
        logs = []
    evidence["relevant_logs"] = logs
    window_start = _utc_datetime(incident.created_at) - timedelta(minutes=15)
    window_end = _utc_datetime(incident.created_at) + timedelta(minutes=15)
    recent_obs = session.scalars(
        select(TelemetryObservation)
        .where(
            TelemetryObservation.timestamp >= window_start,
            TelemetryObservation.timestamp <= window_end,
        )
        .order_by(TelemetryObservation.timestamp.asc())
        .limit(500)
    ).all()
    recent_drift = session.scalars(
        select(AdaptiveDriftEvent)
        .where(
            AdaptiveDriftEvent.timestamp >= window_start,
            AdaptiveDriftEvent.timestamp <= window_end,
        )
        .order_by(AdaptiveDriftEvent.timestamp.asc())
        .limit(50)
    ).all()
    rca_report = correlate_and_investigate(
        service=incident.service,
        kind=incident.kind,
        evidence=evidence,
        observations=[_telemetry_payload(obs) for obs in recent_obs],
        drift_events=[
            {
                "metric_name": d.metric_name,
                "previous_estimate": d.previous_estimate,
                "current_estimate": d.current_estimate,
                "unit": d.unit,
                "timestamp": _iso(d.timestamp),
            }
            for d in recent_drift
        ],
        logs=logs if isinstance(logs, list) else [],
    )
    evidence["rca"] = rca_report
    reasons = (evidence.get("detector") or {}).get("threshold_reasons", [])
    if incident.kind == "api_failure":
        root_cause = "The Order API is returning server errors during the observed request window."
        explanation = f"The measured HTTP 5xx rate is {evidence.get('error_rate', 0):.1f}%. Check the Order API logs and its database dependency before restarting."
    elif incident.kind == "high_latency":
        root_cause = "The Order API response path is slower than its configured threshold."
        explanation = f"Observed average latency reached {evidence.get('api_latency_ms', 0):.0f} ms. Compare application logs and dependency health to distinguish workload from a downstream wait."
    elif incident.service == "database":
        root_cause = "The Order API health endpoint reports its database dependency as unavailable."
        explanation = "The database health check is failing; inspect database availability and connection errors before restarting application services."
    elif reasons:
        root_cause = "One or more observed resource or service metrics crossed configured safety thresholds."
        explanation = "Threshold evidence indicates an abnormal condition, but anomaly detection alone does not establish its cause. Inspect logs and dependency health."
    else:
        root_cause = "Isolation Forest classified the observed metric vector as unusual relative to its trained baseline."
        explanation = "This is a statistical anomaly, not a root-cause determination. Compare the recorded feature values with service logs and dependencies."
    result = InvestigationResult(
        root_cause=root_cause,
        explanation=explanation,
        supporting_evidence=[
            f"CPU: {evidence.get('cpu_percent', 'unavailable')}%",
            f"Memory: {evidence.get('memory_percent', 'unavailable')}%",
            f"API latency: {evidence.get('api_latency_ms', 'unavailable')} ms",
            f"HTTP 5xx rate: {evidence.get('error_rate', 'unavailable')}%",
            *(reasons or ["See the stored detector result and timestamped Order API logs."]),
        ],
        recommended_action="restart_authorized_test_container" if incident.service == "order-api" else "inspect_logs",
        confidence_estimate=None,
        confidence_label="not calibrated",
        source="deterministic",
    )

    api_key = os.getenv("GEMINI_API_KEY", "")
    if api_key and api_key != "your_gemini_api_key_here":
        prompt = {
            "instruction": "Explain only the supplied observed evidence. Do not invent metrics, logs, history, success, or commands. Return JSON with root_cause, explanation, supporting_evidence, recommended_action (restart_authorized_test_container|inspect_logs|observe), confidence_estimate (null), confidence_label, source (gemini). Confidence is not calibrated.",
            "incident": _incident_payload(incident),
            "evidence": evidence,
        }
        try:
            async with httpx.AsyncClient(timeout=12) as client:
                response = await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                    params={"key": api_key},
                    json={
                        "contents": [{"parts": [{"text": json.dumps(prompt)}]}],
                        "generationConfig": {"responseMimeType": "application/json"},
                    },
                )
            response.raise_for_status()
            answer = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            llm_result = InvestigationResult.model_validate_json(answer)
            allowed_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", json.dumps(prompt)))
            answer_numbers = set(re.findall(r"\b\d+(?:\.\d+)?\b", f"{llm_result.root_cause} {llm_result.explanation}"))
            if not answer_numbers.issubset(allowed_numbers):
                raise ValueError("Gemini response included numeric claims absent from the observed evidence")
            llm_result.supporting_evidence = result.supporting_evidence
            llm_result.confidence_estimate = None
            llm_result.confidence_label = "not calibrated"
            llm_result.source = "gemini"
            result = llm_result
        except Exception as exc:
            logger.warning("Gemini investigation failed; using deterministic evidence summary: %s", type(exc).__name__)

    evidence["investigation_source"] = result.source
    evidence["confidence_label"] = result.confidence_label
    evidence["supporting_evidence"] = result.supporting_evidence
    incident.evidence = evidence
    incident.root_cause = result.root_cause
    incident.explanation = result.explanation
    incident.recommended_action = result.recommended_action
    if incident.status == "active":
        incident.status = "investigating"
    _audit(session, "investigation_completed", details={"source": result.source}, incident_id=incident.id)
    session.commit()
    return result


def _verification_metrics(session: Session) -> dict[str, Any]:
    return _sample_payload(_record_snapshot(session))


@app.post("/api/incidents/{incident_id}/approve")
def approve_recovery(
    incident_id: int,
    payload: ApprovalRequest,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    incident = session.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    if incident.service != "order-api" or incident.status not in {"active", "investigating", "recovery_pending"}:
        raise HTTPException(status_code=409, detail="This incident is not eligible for the allowlisted Order API restart")
    if incident.decision is not None:
        raise HTTPException(status_code=409, detail="A recovery decision has already been recorded")
    if not LOCAL_TEST_MODE:
        raise HTTPException(status_code=403, detail="Recovery is disabled outside the local test environment")
    try:
        validate_approval_request(action=payload.action, expires_at=payload.expires_at)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    incident.decision = "approved"
    incident.approved_by = principal.subject
    incident.status = "recovery_pending"
    _audit(session, "recovery_approved", actor=principal.subject, incident_id=incident.id, details={"action": payload.action, "dry_run": payload.dry_run})
    session.commit()
    if payload.dry_run:
        incident.verification = {
            "outcome": "dry_run",
            "detail": "Dry-run mode enabled; no container restart was executed.",
            "health_check": {"status": "not_run"},
            "before": incident.evidence,
            "after": {},
            "duration_seconds": 0.0,
            "verified_at": utc_now().isoformat(),
        }
        incident.status = "investigating"
        _audit(session, "recovery_dry_run", actor=principal.subject, incident_id=incident.id, details=incident.verification)
        session.commit()
        return _incident_payload(incident)
    started = time.monotonic()
    before = incident.evidence
    restart_completed = False

    try:
        pre_action_health = _http_json(f"{ORDER_API_URL}/health", timeout=2)
        _audit(
            session,
            "recovery_pre_action_health_check",
            actor=principal.subject,
            incident_id=incident.id,
            details=pre_action_health,
        )
        session.commit()
        import docker

        client = docker.from_env(timeout=5)
        container = client.containers.get(AUTHORIZED_CONTAINER)
        if container.labels.get("com.docker.compose.service") != "order-api":
            raise RuntimeError("Container does not carry the expected Compose service label")
        container.restart(timeout=5)
        incident.executed_action = "restart_authorized_test_container"
        restart_completed = True
        container.reload()
        container_status = container.status
        health_data: dict[str, Any] = {}
        for attempt in range(3):
            try:
                health_data = _http_json(f"{ORDER_API_URL}/health", timeout=2)
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(1)
        health_data["container_status"] = container_status
        after = _verification_metrics(session)
        healthy = container_status == "running" and health_data.get("status") == "healthy" and health_data.get("database") == "healthy"
        telemetry_observed = after.get("telemetry_scope") == "order-api-container"
        verification_metrics_available = all(
            after.get(name) is not None
            for name in ("cpu_percent", "memory_percent", "error_rate", "api_latency_ms")
        )
        stable = verification_metrics_available and (
            after["cpu_percent"] < 85
            and after["memory_percent"] < 90
            and after["error_rate"] < 5
            and after["api_latency_ms"] < 2000
        )
        if not telemetry_observed:
            outcome = "inconclusive"
            detail = "Service health responded, but container-level resource telemetry was unavailable for verification."
        elif not verification_metrics_available:
            outcome = "inconclusive"
            detail = "Service health responded, but required post-action metrics were unavailable for verification."
        elif healthy and stable:
            outcome = "successful"
            detail = "Container, application health, and observed resource/API metrics meet verification thresholds."
        else:
            outcome = "unsuccessful"
            detail = "Post-restart container health or observed resource/API metrics remain outside verification thresholds."
        incident.status = "resolved" if outcome == "successful" else "recovery_failed"
    except Exception as exc:
        health_data = {"status": "unavailable", "detail": str(exc)[:200]}
        after = {}
        outcome = "inconclusive" if restart_completed else "unsuccessful"
        detail = (
            "Restart completed, but post-action verification could not be collected."
            if restart_completed
            else "Restart was not completed; no recovery success is claimed."
        )
        incident.status = "recovery_failed"

    incident.verification = {
        "outcome": outcome,
        "detail": detail,
        "health_check": health_data,
        "before": before,
        "after": after,
        "duration_seconds": round(time.monotonic() - started, 2),
        "verified_at": utc_now().isoformat(),
    }
    _audit(session, "recovery_verified", actor=principal.subject, incident_id=incident.id, details=incident.verification)
    session.commit()
    return _incident_payload(incident)


@app.post("/api/incidents/{incident_id}/reject")
def reject_recovery(
    incident_id: int,
    payload: RejectionRequest,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    incident = session.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    if incident.decision is not None:
        raise HTTPException(status_code=409, detail="A decision has already been recorded")
    incident.decision = "rejected"
    incident.status = "rejected"
    incident.verification = {"outcome": "not_run", "reason": payload.reason}
    _audit(session, "recovery_rejected", actor=principal.subject, incident_id=incident.id, details={"reason": payload.reason})
    session.commit()
    return _incident_payload(incident)


@app.get("/api/incidents/{incident_id}/verification")
def verification(
    incident_id: int,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> dict[str, Any]:
    incident = session.get(Incident, incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident.verification or {"outcome": "not_run"}


@app.get("/api/audit-logs")
def audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    events = session.scalars(select(AuditEvent).order_by(AuditEvent.timestamp.desc()).limit(limit)).all()
    return [
        {
            "id": event.id,
            "incident_id": event.incident_id,
            "timestamp": _iso(event.timestamp),
            "actor": event.actor,
            "action": event.action,
            "details": event.details,
        }
        for event in events
    ]


def _simulate(scenario: str, payload: SimulationRequest, session: Session) -> dict[str, Any]:
    if not LOCAL_TEST_MODE:
        raise HTTPException(status_code=403, detail="Failure injection is enabled only in the local test environment")
    try:
        with httpx.Client(timeout=3) as client:
            response = client.post(
                f"{ORDER_API_URL}/admin/simulate",
                json={"scenario": scenario, "duration_seconds": payload.duration_seconds},
            )
        if response.status_code == 409:
            raise HTTPException(status_code=409, detail="A failure simulation is already active")
        response.raise_for_status()
        result = response.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Local Order API simulation service unavailable: {type(exc).__name__}") from exc
    _audit(session, "failure_simulation_started", details=result)
    session.commit()
    return {
        "scenario": scenario,
        "status": result.get("status", "active"),
        "duration_seconds": payload.duration_seconds,
        "note": "The bounded local injection is active. Metrics and incident state reflect subsequent observations.",
    }


@app.post("/api/simulations/cpu")
def simulate_cpu(
    payload: SimulationRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    return _simulate("cpu", payload, session)


@app.post("/api/simulations/memory")
def simulate_memory(
    payload: SimulationRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    return _simulate("memory", payload, session)


@app.post("/api/simulations/api-failure")
def simulate_api_failure(
    payload: SimulationRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    return _simulate("api-failure", payload, session)


@app.post("/api/simulations/latency")
def simulate_latency(
    payload: SimulationRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    return _simulate("latency", payload, session)


@app.post("/api/simulations/database-failure")
def simulate_database_failure(
    payload: SimulationRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    return _simulate("database-failure", payload, session)


@app.get("/metrics")
@app.get("/metrics/prometheus")
def prometheus_metrics(session: Session = Depends(get_session)) -> Response:
    _record_snapshot(session)
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/logs")
def application_logs(
    limit: int = Query(default=50, ge=1, le=200),
    _: Principal = Depends(require_roles("viewer")),
) -> list[dict[str, Any]]:
    try:
        return _http_json(f"{ORDER_API_URL}/logs?limit={limit}")
    except (URLError, ValueError) as error:
        raise HTTPException(
            status_code=502,
            detail=f"Order API logs are unavailable ({type(error).__name__})",
        ) from error


class AnalyzeRequest(BaseModel):
    input: str = Field(..., min_length=1)
    context: dict[str, Any] = Field(default_factory=dict)


class MLPredictionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    data_source: Literal["live", "simulated"] = "live"
    metrics: dict[str, Any] | None = None
    observed_at: datetime | None = None


@app.post("/api/analyze")
def analyze(payload: AnalyzeRequest, _: Principal = Depends(require_roles("operator"))) -> dict[str, Any]:
    return {
        "summary": f"Sentinel AI accepts evidence-driven investigation requests ({len(payload.input.strip())} characters).",
        "recommendations": ["Use /api/incidents/{incident_id}/investigate for an observed incident."],
        "metadata": {"source": "compatibility", "context_keys": list(payload.context)},
    }


@app.get("/api/ml/status")
def ml_status(_: Principal = Depends(require_roles("viewer"))) -> dict[str, Any]:
    return get_model_status()


@app.get("/api/ml/model-info")
def ml_model_info(_: Principal = Depends(require_roles("viewer"))) -> dict[str, Any]:
    return get_model_info()


@app.get("/api/ml/evaluation")
def ml_evaluation(_: Principal = Depends(require_roles("viewer"))) -> dict[str, Any]:
    return get_evaluation_report()


@app.post("/api/ml/predict")
def ml_predict(
    payload: MLPredictionRequest,
    session: Session = Depends(get_session),
    _: Principal = Depends(require_roles("operator")),
) -> dict[str, Any]:
    metrics = payload.metrics
    if metrics is None:
        metrics = {
            key: value
            for key, value in (payload.model_extra or {}).items()
            if key not in {"data_source", "observed_at"}
        }
    observed_at = payload.observed_at or utc_now()
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise HTTPException(status_code=422, detail="observed_at must include a timezone")
    if observed_at > utc_now():
        raise HTTPException(status_code=422, detail="observed_at cannot be in the future")
    try:
        normalized = validate_metrics(metrics)
        prediction = predict_anomaly(normalized, data_source=payload.data_source)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    saved = MLPrediction(
        timestamp=observed_at.astimezone(timezone.utc),
        data_source=payload.data_source,
        metrics=normalized,
        is_anomaly=prediction["is_anomaly"],
        anomaly_score=prediction["anomaly_score"],
        model_status=prediction["model_status"],
        model_version=prediction["model_version"],
        method=prediction["method"],
    )
    session.add(saved)
    session.commit()
    session.refresh(saved)

    incident_id = None
    incident_eligible = bool(
        prediction.get("alert_eligible")
        or (
            prediction.get("model_anomaly")
            and prediction.get("deployment_eligible")
        )
    )
    if incident_eligible:
        service = "order-api" if normalized.get("cpu_percent") is not None else "host"
        evidence = {
            **normalized,
            "ml_prediction": prediction,
            "prediction_id": saved.id,
            "observed_at": _iso(saved.timestamp),
        }
        incident = _open_incident(
            session,
            service,
            "ml_anomaly",
            "warning",
            "Isolation Forest or fallback threshold detected anomalous metrics.",
            evidence,
        )
        incident_id = incident.id
        saved.incident_id = incident_id
        session.commit()

    return {
        **prediction,
        "alert_eligible": incident_eligible,
        "prediction_id": saved.id,
        "timestamp": _iso(saved.timestamp),
        "incident_id": incident_id,
    }
