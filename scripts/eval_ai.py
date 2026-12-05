"""
AI Output Evaluation Script (Section 5.1 Deliverable)
Evaluates Project Sentinel's RCA & Remediation Planner across canonical cloud failure scenarios.

Run from repo root:
  backend/.venv/bin/python scripts/eval_ai.py
"""
from __future__ import annotations

from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from ai.agents import investigate_and_plan
from sentinel.detector import detector
from sentinel.store import store
from services.simulator import CloudServiceSimulator


TEST_CASES = [
    {
        "name": "CPU Saturation on orders-api",
        "fault_type": "cpu_spike",
        "service_id": "orders-api",
        "expected_service": "orders-api",
        "expected_actions": {"scale_replicas", "restart_service"},
    },
    {
        "name": "Memory Leak on orders-api",
        "fault_type": "memory_leak",
        "service_id": "orders-api",
        "expected_service": "orders-api",
        "expected_actions": {"restart_service", "flush_cache"},
    },
    {
        "name": "Bad Deployment v2.5.0-rc1 on orders-api",
        "fault_type": "bad_deploy",
        "service_id": "orders-api",
        "expected_service": "orders-api",
        "expected_actions": {"rollback_deploy"},
    },
    {
        "name": "DB Connection Pool Exhaustion on postgres-db",
        "fault_type": "db_pool_exhaustion",
        "service_id": "postgres-db",
        "expected_service": "postgres-db",
        "expected_actions": {"reset_db_pool"},
    },
    {
        "name": "Predictive Load Surge on api-gateway",
        "fault_type": "traffic_surge",
        "service_id": "api-gateway",
        "expected_service": "api-gateway",
        "expected_actions": {"scale_replicas"},
    },
]


def main() -> int:
    passed = 0
    print("=== Project Sentinel AI Evaluation ===")
    for tc in TEST_CASES:
        sim = CloudServiceSimulator()
        sim.inject_fault(tc["fault_type"], tc["service_id"])
        telemetry = sim.sample_telemetry()
        anomalies = detector.detect(telemetry)
        rca = investigate_and_plan(anomalies, telemetry, store.knowledge_base, autonomous_mode=True)

        service_ok = rca["root_service"] == tc["expected_service"]
        action_ok = rca["recommended_action"] in tc["expected_actions"]
        ok = service_ok and action_ok
        passed += int(ok)

        status = "PASS" if ok else "FAIL"
        print(
            f"[{status}] {tc['name']} -> "
            f"service={rca['root_service']} action={rca['recommended_action']} "
            f"(risk={rca['risk_level']}, model={rca['model_used']}, conf={rca['confidence']})"
        )

    accuracy = (passed / len(TEST_CASES)) * 100
    print(f"\nSummary: {passed}/{len(TEST_CASES)} passed ({accuracy:.1f}% accuracy)")
    return 0 if passed == len(TEST_CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())

