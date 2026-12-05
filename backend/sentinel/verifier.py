from __future__ import annotations

from datetime import datetime
from typing import Any

from services.simulator import RECOVERY_ACTIONS, simulator
from sentinel.store import now_iso, store


def execute_and_verify(
    incident: dict[str, Any],
    action: str,
    target_service: str | None = None,
    actor: str = "sentinel-autonomous",
) -> dict[str, Any]:
    """Execute recovery workflow and verify service health afterwards."""
    service_id = target_service or incident["rca"]["root_service"]

    exec_result = simulator.apply_recovery(service_id, action)
    ts = now_iso()
    incident["executed_action"] = {
        "action": action,
        "service_id": service_id,
        "actor": actor,
        "timestamp": ts,
    }
    incident["timeline"].append(
        {
            "timestamp": ts,
            "stage": "remediation",
            "message": f"{actor} executed '{action}' on {service_id}.",
        }
    )

    post_telemetry = simulator.sample_telemetry()
    target_snap = next((s for s in post_telemetry if s["id"] == service_id), None)
    all_healthy = all(s["status"] == "healthy" for s in post_telemetry)
    verified = bool(
        exec_result["fault_cleared"]
        and target_snap
        and target_snap["status"] == "healthy"
        and all_healthy
    )

    checked_ts = now_iso()
    if verified:
        incident["status"] = "resolved"
        incident["resolved_at"] = checked_ts
        try:
            start_dt = datetime.fromisoformat(incident["created_at"])
            end_dt = datetime.fromisoformat(checked_ts)
            incident["mttr_seconds"] = round(max((end_dt - start_dt).total_seconds(), 0.5), 1)
        except ValueError:
            incident["mttr_seconds"] = 1.0

        incident["verification"] = {
            "verified": True,
            "checked_at": checked_ts,
            "post_status": target_snap["status"] if target_snap else "unknown",
            "post_metrics": target_snap["metrics"] if target_snap else {},
            "message": "Service metrics and dependent nodes returned to healthy baseline.",
        }
        incident["timeline"].append(
            {
                "timestamp": checked_ts,
                "stage": "verification",
                "message": f"Verifier Agent confirmed recovery in {incident['mttr_seconds']}s.",
            }
        )
        store.record_resolution(service_id, incident["rca"]["root_cause"], action)
        store.add_audit(actor, action, service_id, "resolved", f"Verified in {incident['mttr_seconds']}s")
    else:
        fallback = incident["rca"].get("alternative_action") or _suggest_fallback(action)
        incident["status"] = "verification_failed"
        incident["verification"] = {
            "verified": False,
            "checked_at": checked_ts,
            "post_status": target_snap["status"] if target_snap else "unknown",
            "post_metrics": target_snap["metrics"] if target_snap else {},
            "fallback_action": fallback,
            "message": f"Action '{action}' did not clear underlying fault. Suggest '{fallback}'.",
        }
        incident["timeline"].append(
            {
                "timestamp": checked_ts,
                "stage": "verification",
                "message": f"Verification failed after '{action}'. Suggested fallback: '{fallback}'.",
            }
        )
        store.add_audit(actor, action, service_id, "failed_verification", f"Fallback: {fallback}")

    incident["updated_at"] = checked_ts
    store.save_incident(incident)
    return incident


def _suggest_fallback(failed_action: str) -> str:
    for candidate in RECOVERY_ACTIONS:
        if candidate != failed_action:
            return candidate
    return "restart_service"
