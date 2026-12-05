from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ai.agents import investigate_and_plan
from sentinel.detector import detector
from sentinel.store import now_iso, store
from sentinel.verifier import execute_and_verify
from services.simulator import simulator

router = APIRouter(prefix="/sentinel", tags=["Track 2: Anomaly Detection & Verification"])


class ModeRequest(BaseModel):
    autonomous_mode: bool


class ApproveRequest(BaseModel):
    action: str | None = None
    service_id: str | None = None
    approved_by: str = "human-operator"


@router.get("/state")
def get_sentinel_state():
    """Return KPI stats, incidents, audit log, knowledge base, and autonomy mode."""
    return {
        "autonomous_mode": store.autonomous_mode,
        "stats": store.get_stats(),
        "incidents": store.incidents[:20],
        "audit_log": store.audit_log[:30],
        "knowledge_base": store.knowledge_base[:15],
    }


@router.post("/mode")
def set_mode(payload: ModeRequest):
    """Toggle autonomous remediation for low-risk fixes."""
    store.autonomous_mode = payload.autonomous_mode
    store.add_audit(
        "human-operator",
        "set_autonomous_mode",
        "sentinel",
        "updated",
        f"autonomous_mode={payload.autonomous_mode}",
    )
    return {"autonomous_mode": store.autonomous_mode}


@router.post("/scan")
def scan_and_respond():
    """Sample telemetry, detect anomalies, run multi-agent AI RCA, and remediate/gate."""
    telemetry = simulator.sample_telemetry()
    anomalies = detector.detect(telemetry)

    if not anomalies:
        return {
            "status": "healthy",
            "anomalies_detected": 0,
            "incident": None,
            "telemetry": telemetry,
        }

    existing = store.find_active_incident()
    if existing:
        return {
            "status": "active_incident_exists",
            "anomalies_detected": len(anomalies),
            "incident": existing,
            "telemetry": telemetry,
        }

    rca = investigate_and_plan(
        anomalies=anomalies,
        telemetry=telemetry,
        knowledge_base=store.knowledge_base,
        autonomous_mode=store.autonomous_mode,
    )
    incident = store.create_incident(anomalies, rca)
    store.add_audit(
        "sentinel-detector",
        "create_incident",
        rca["root_service"],
        incident["status"],
        rca["root_cause"],
    )

    if not rca["requires_approval"] and store.autonomous_mode:
        execute_and_verify(
            incident,
            action=rca["recommended_action"],
            target_service=rca["root_service"],
            actor="sentinel-autonomous",
        )
    else:
        incident["timeline"].append(
            {
                "timestamp": now_iso(),
                "stage": "safeguard",
                "message": (
                    f"Action '{rca['recommended_action']}' ({rca['risk_level']} risk) "
                    "paused for human approval."
                ),
            }
        )
        store.save_incident(incident)

    return {
        "status": incident["status"],
        "anomalies_detected": len(anomalies),
        "incident": incident,
        "telemetry": simulator.sample_telemetry(),
    }


@router.post("/incidents/{incident_id}/approve")
def approve_incident_action(incident_id: str, payload: ApproveRequest):
    """Approve and execute a recovery action with post-remediation verification."""
    incident = store.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    action = payload.action or incident["rca"]["recommended_action"]
    service_id = payload.service_id or incident["rca"]["root_service"]

    try:
        updated = execute_and_verify(
            incident,
            action=action,
            target_service=service_id,
            actor=payload.approved_by,
        )
        return {"incident": updated, "telemetry": simulator.sample_telemetry()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/incidents/{incident_id}/reject")
def reject_incident_action(incident_id: str):
    """Reject the proposed remediation action and record human override."""
    incident = store.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    ts = now_iso()
    incident["status"] = "rejected"
    incident["updated_at"] = ts
    incident["timeline"].append(
        {
            "timestamp": ts,
            "stage": "safeguard",
            "message": "Human operator rejected proposed remediation action.",
        }
    )
    store.save_incident(incident)
    store.add_audit("human-operator", "reject_remediation", incident["rca"]["root_service"], "rejected")
    return {"incident": incident}


@router.get("/incidents/{incident_id}/report")
def get_incident_report(incident_id: str):
    """Generate a structured Post-Incident Recovery Report (Markdown + JSON)."""
    incident = store.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    rca = incident["rca"]
    lines = [
        f"# Post-Incident Recovery Report: {incident['id']}",
        f"- **Status:** {incident['status']} ({incident.get('priority', 'P1')})",
        f"- **Created:** {incident['created_at']}",
        f"- **Resolved:** {incident.get('resolved_at') or 'Pending'}",
        f"- **MTTR:** {incident.get('mttr_seconds') or 'N/A'}s",
        "",
        "## Root Cause Analysis",
        f"- **Root Service:** `{rca['root_service']}`",
        f"- **Impacted Chain:** {' -> '.join(rca['affected_chain'])}",
        f"- **Model & Confidence:** {rca['model_used']} ({int(rca['confidence'] * 100)}%)",
        f"- **Summary:** {rca['root_cause']}",
        "",
        "## Operational Evidence",
        *[f"- `{ev}`" for ev in rca.get("evidence", [])],
        "",
        "## Remediation & Verification",
        f"- **Recommended Action:** `{rca['recommended_action']}` (Risk: {rca['risk_level']})",
        f"- **Executed:** {incident['executed_action']['action'] if incident.get('executed_action') else 'Not yet executed'}",
        f"- **Verification:** {incident['verification']['message'] if incident.get('verification') else 'Pending'}",
        "",
        "## Incident Timeline",
        *[f"- [{t['timestamp']}] **{t['stage'].upper()}**: {t['message']}" for t in incident.get("timeline", [])],
    ]
    return {"incident_id": incident_id, "markdown": "\n".join(lines), "incident": incident}
