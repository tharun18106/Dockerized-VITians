from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from services.simulator import FAULT_CATALOG, RECOVERY_ACTIONS, SERVICE_EDGES, simulator

router = APIRouter(prefix="/services", tags=["Track 1: Target Services & Chaos"])


class ChaosRequest(BaseModel):
    fault_type: str
    service_id: str | None = None


class RecoverRequest(BaseModel):
    service_id: str
    action: str


@router.get("/telemetry")
def get_telemetry():
    """Return live metrics, sparkline series, logs, dependency edges, and fault catalog."""
    return {
        "services": simulator.sample_telemetry(),
        "edges": SERVICE_EDGES,
        "fault_catalog": FAULT_CATALOG,
        "recovery_actions": {
            k: {"label": v["label"], "risk_level": v["risk_level"]}
            for k, v in RECOVERY_ACTIONS.items()
        },
    }


@router.post("/chaos")
def trigger_chaos(payload: ChaosRequest):
    """Inject a controlled fault into a target cloud service."""
    try:
        updated = simulator.inject_fault(payload.fault_type, payload.service_id)
        return {"status": "fault_injected", "service": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/recover")
def trigger_recovery(payload: RecoverRequest):
    """Execute a controlled recovery action on a target service."""
    try:
        result = simulator.apply_recovery(payload.service_id, payload.action)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reset")
def reset_environment():
    """Reset all simulated services back to healthy baseline."""
    simulator.reset()
    return {"status": "reset", "services": simulator.sample_telemetry()}
