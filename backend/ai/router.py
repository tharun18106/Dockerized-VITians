from typing import Any
from fastapi import APIRouter
from pydantic import BaseModel, Field

from ai.agents import investigate_and_plan
from sentinel.store import store
from services.simulator import simulator

router = APIRouter(prefix="/ai", tags=["Track 3: AI Agents & Evaluation"])


class RcaRequest(BaseModel):
    anomalies: list[dict[str, Any]] = Field(default_factory=list)
    telemetry: list[dict[str, Any]] | None = None


@router.post("/rca")
def run_rca(payload: RcaRequest):
    """Run AI Root Cause Analysis & Remediation Planning directly."""
    telemetry = payload.telemetry or simulator.sample_telemetry()
    anomalies = payload.anomalies or [
        {
            "service_id": s["id"],
            "service_name": s["name"],
            "status": s["status"],
            "severity": "warning",
            "reasons": ["Manual RCA probe"],
            "metrics": s["metrics"],
        }
        for s in telemetry
    ]
    return investigate_and_plan(
        anomalies=anomalies,
        telemetry=telemetry,
        knowledge_base=store.knowledge_base,
        autonomous_mode=store.autonomous_mode,
    )

