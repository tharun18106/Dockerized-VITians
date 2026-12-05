"""Non-executing allowlisted recovery recommendations and safe execution helpers."""

from datetime import datetime, timezone
from typing import Any


ALLOWLISTED_ACTIONS = frozenset({"restart_authorized_test_container"})
DEFAULT_COOLDOWN_SECONDS = 60


_RECOMMENDATIONS = {
    "cpu_utilization": ("investigate_cpu_intensive_processes", "Inspect process-level CPU consumers and recent workload changes."),
    "memory_utilization": ("investigate_possible_memory_leak", "Inspect process memory growth, allocation errors, and recent releases."),
    "disk_utilization": ("inspect_disk_capacity", "Inspect filesystem capacity and retention policy before changing storage."),
    "disk_read_bytes_per_second": ("inspect_disk_io", "Inspect storage latency, queue depth, and workload before resizing or restarting."),
    "disk_write_bytes_per_second": ("inspect_disk_io", "Inspect storage latency, queue depth, and workload before resizing or restarting."),
    "network_receive_bytes_per_second": ("check_network_connectivity", "Check network path, packet loss, and dependency reachability."),
    "network_transmit_bytes_per_second": ("check_network_connectivity", "Check network path, packet loss, and dependency reachability."),
    "api_response_latency_ms": ("inspect_api_latency", "Inspect request traces, dependency timings, and application logs."),
    "http_error_rate": ("inspect_api_error_logs", "Inspect response codes, application logs, and dependency health."),
    "service_availability": ("restart_unhealthy_service", "Check service health and dependencies; consider only an approved allowlisted restart."),
}


def build_recovery_recommendation(incident: dict[str, Any]) -> dict[str, Any]:
    evidence = incident.get("evidence") or {}
    observations = evidence.get("observations") or []
    recommendations: list[dict[str, Any]] = []
    seen: set[str] = set()
    for observation in observations:
        metric_name = observation.get("metric_name")
        recommendation = _RECOMMENDATIONS.get(metric_name)
        if recommendation is None or recommendation[0] in seen:
            continue
        seen.add(recommendation[0])
        recommendations.append(
            {
                "operation": recommendation[0],
                "rationale": recommendation[1],
                "expected_benefits": "May clear transient resource contention or hung worker state.",
                "risks": "Brief service interruption for in-flight requests.",
                "prerequisites": ["Operator OIDC authorization", "Pre-action health check", "Allowlisted target verification"],
                "rollback_strategy": "Halt further restarts, preserve logs/telemetry, and escalate to service owner.",
                "allowlisted": True,
                "execution_available": False,
            }
        )
    if not recommendations:
        if incident.get("kind") == "high_latency":
            action = "inspect_api_latency"
        elif incident.get("kind") == "api_failure":
            action = "inspect_api_error_logs"
        elif incident.get("service") == "order-api":
            action = "inspect_api_error_logs"
        else:
            action = "inspect_logs"
        recommendations.append(
            {
                "operation": action,
                "rationale": "Review recorded evidence and service logs before considering an action.",
                "allowlisted": True,
                "execution_available": False,
            }
        )
    return {
        "incident_id": incident.get("id"),
        "recommendations": recommendations,
        "approval_required": True,
        "pre_action_health_check_required": True,
        "post_action_health_check_required": True,
        "audit_required": True,
        "rollback_or_escalation": "If health checks fail, stop further actions, preserve evidence, and escalate to the service owner.",
        "autonomous_recovery_enabled": False,
        "dry_run_default": True,
        "allowlisted_actions": sorted(ALLOWLISTED_ACTIONS),
        "root_cause_established": bool(incident.get("root_cause")),
    }


def verify_post_recovery(
    *,
    before: dict[str, Any],
    after: dict[str, Any],
    health_data: dict[str, Any],
    telemetry_fresh: bool = True,
) -> dict[str, Any]:
    """Compare before/after health and telemetry; never claim success from command exit alone."""
    if not telemetry_fresh:
        return {
            "outcome": "inconclusive",
            "rollback_recommended": True,
            "detail": "Post-action telemetry is stale or unavailable; cannot verify recovery.",
        }
    healthy = (
        health_data.get("status") == "healthy"
        and health_data.get("database") == "healthy"
    )
    required = ("cpu_percent", "memory_percent", "error_rate", "api_latency_ms")
    if not all(after.get(k) is not None for k in required):
        return {
            "outcome": "inconclusive",
            "rollback_recommended": True,
            "detail": "Required post-action metrics are missing; cannot verify recovery.",
        }
    stable = (
        float(after["cpu_percent"]) < 85.0
        and float(after["memory_percent"]) < 90.0
        and float(after["error_rate"]) < 5.0
        and float(after["api_latency_ms"]) < 2000.0
    )
    if healthy and stable:
        return {
            "outcome": "successful",
            "rollback_recommended": False,
            "detail": "Health endpoints and observed resource/API metrics meet verification thresholds.",
        }
    return {
        "outcome": "unsuccessful",
        "rollback_recommended": True,
        "detail": "Post-action health or metrics remain degraded; rollback/escalation recommended.",
    }


def validate_approval_request(
    *,
    action: str,
    expires_at: datetime | None,
    now: datetime | None = None,
) -> None:
    if action not in ALLOWLISTED_ACTIONS:
        raise ValueError(f"Action '{action}' is not in the recovery allowlist")
    if expires_at is not None:
        current = now or datetime.now(timezone.utc)
        exp = expires_at.replace(tzinfo=timezone.utc) if expires_at.tzinfo is None else expires_at.astimezone(timezone.utc)
        if exp <= current:
            raise ValueError("Approval request has expired")
