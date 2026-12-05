from __future__ import annotations

from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import random
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


FAULT_CATALOG: dict[str, dict[str, Any]] = {
    "cpu_spike": {
        "label": "CPU Saturation Spike",
        "default_service": "orders-api",
        "description": "Sudden compute surge saturating worker threads.",
    },
    "memory_leak": {
        "label": "Memory Leak & GC Thrashing",
        "default_service": "orders-api",
        "description": "Unbounded heap growth triggering long GC pauses.",
    },
    "bad_deploy": {
        "label": "Faulty Release Rollout (v2.5.0-rc1)",
        "default_service": "orders-api",
        "description": "Broken release throwing HTTP 500/502 errors.",
    },
    "db_pool_exhaustion": {
        "label": "DB Connection Pool Exhaustion",
        "default_service": "postgres-db",
        "description": "Connection slots exhausted causing cascading timeouts.",
    },
    "traffic_surge": {
        "label": "Predictive Load Surge (API Gateway)",
        "default_service": "api-gateway",
        "description": "Rising ingress traffic pushing edge capacity toward saturation.",
    },
}

RECOVERY_ACTIONS: dict[str, dict[str, Any]] = {
    "restart_service": {
        "label": "Restart Service Container",
        "risk_level": "low",
        "fixes": {"cpu_spike", "memory_leak"},
    },
    "scale_replicas": {
        "label": "Scale Replicas (+2)",
        "risk_level": "low",
        "fixes": {"cpu_spike", "traffic_surge"},
    },
    "flush_cache": {
        "label": "Flush Redis Cache",
        "risk_level": "medium",
        "fixes": {"memory_leak"},
    },
    "rollback_deploy": {
        "label": "Rollback Deployment (v2.4.1)",
        "risk_level": "high",
        "fixes": {"bad_deploy"},
    },
    "reset_db_pool": {
        "label": "Reset DB Connection Pool",
        "risk_level": "high",
        "fixes": {"db_pool_exhaustion"},
    },
}

SERVICE_EDGES: list[dict[str, str]] = [
    {"from": "api-gateway", "to": "orders-api"},
    {"from": "api-gateway", "to": "redis-cache"},
    {"from": "orders-api", "to": "redis-cache"},
    {"from": "orders-api", "to": "postgres-db"},
]


class CloudServiceSimulator:
    """In-memory simulator for interconnected cloud microservices, faults, and recovery."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.services: dict[str, dict[str, Any]] = {
            "api-gateway": {
                "id": "api-gateway",
                "name": "API Gateway",
                "tier": "edge",
                "depends_on": ["orders-api", "redis-cache"],
                "version": "v1.12.0",
                "replicas": 2,
                "hourly_cost_usd": 14.5,
                "base_cpu": 22.0,
                "base_memory": 38.0,
                "base_latency_ms": 24.0,
                "base_error_rate": 0.1,
                "active_fault": None,
                "logs": [f"{_now_iso()} INFO [api-gateway] Edge routing healthy (TLS 1.3)"],
                "series": deque(maxlen=20),
            },
            "orders-api": {
                "id": "orders-api",
                "name": "Orders Service",
                "tier": "compute",
                "depends_on": ["redis-cache", "postgres-db"],
                "version": "v2.4.1",
                "replicas": 2,
                "hourly_cost_usd": 28.0,
                "base_cpu": 28.0,
                "base_memory": 44.0,
                "base_latency_ms": 48.0,
                "base_error_rate": 0.2,
                "active_fault": None,
                "logs": [f"{_now_iso()} INFO [orders-api] Worker pool ready (v2.4.1)"],
                "series": deque(maxlen=20),
            },
            "redis-cache": {
                "id": "redis-cache",
                "name": "Redis Cache",
                "tier": "cache",
                "depends_on": [],
                "version": "v7.2",
                "replicas": 1,
                "hourly_cost_usd": 9.0,
                "base_cpu": 14.0,
                "base_memory": 41.0,
                "base_latency_ms": 6.0,
                "base_error_rate": 0.0,
                "active_fault": None,
                "logs": [f"{_now_iso()} INFO [redis-cache] Cache hit ratio 96.4%"],
                "series": deque(maxlen=20),
            },
            "postgres-db": {
                "id": "postgres-db",
                "name": "Postgres Primary",
                "tier": "database",
                "depends_on": [],
                "version": "v16.1",
                "replicas": 1,
                "hourly_cost_usd": 36.0,
                "base_cpu": 25.0,
                "base_memory": 52.0,
                "base_latency_ms": 18.0,
                "base_error_rate": 0.05,
                "active_fault": None,
                "logs": [f"{_now_iso()} INFO [postgres-db] Active connections: 18/100"],
                "series": deque(maxlen=20),
            },
        }
        self.history: list[dict[str, Any]] = []
        # Seed a few healthy baseline points so sparklines render immediately
        for _ in range(8):
            self.sample_telemetry()

    def _append_log(self, service_id: str, line: str) -> None:
        logs = self.services[service_id]["logs"]
        logs.append(f"{_now_iso()} {line}")
        if len(logs) > 30:
            del logs[:-30]

    def sample_telemetry(self) -> list[dict[str, Any]]:
        """Sample current metrics across all services, propagating downstream impact."""
        raw_faults = {sid: svc["active_fault"] for sid, svc in self.services.items()}
        snapshots: list[dict[str, Any]] = []

        for sid, svc in self.services.items():
            cpu = svc["base_cpu"] + random.uniform(-2.5, 2.5)
            memory = svc["base_memory"] + random.uniform(-1.5, 1.5)
            latency = svc["base_latency_ms"] + random.uniform(-4.0, 5.0)
            error_rate = max(0.0, svc["base_error_rate"] + random.uniform(-0.05, 0.1))

            fault = svc["active_fault"]
            if fault == "cpu_spike":
                cpu = 92.0 + random.uniform(0.0, 6.0)
                latency = 720.0 + random.uniform(0.0, 180.0)
                error_rate = 6.5 + random.uniform(0.0, 3.0)
            elif fault == "memory_leak":
                memory = 93.0 + random.uniform(0.0, 5.5)
                cpu = 68.0 + random.uniform(0.0, 8.0)
                latency = 460.0 + random.uniform(0.0, 120.0)
                error_rate = 4.2 + random.uniform(0.0, 2.0)
            elif fault == "bad_deploy":
                cpu = 58.0 + random.uniform(0.0, 7.0)
                latency = 340.0 + random.uniform(0.0, 90.0)
                error_rate = 31.0 + random.uniform(0.0, 9.0)
            elif fault == "db_pool_exhaustion":
                cpu = 81.0 + random.uniform(0.0, 7.0)
                latency = 1240.0 + random.uniform(0.0, 320.0)
                error_rate = 24.0 + random.uniform(0.0, 7.0)
            elif fault == "traffic_surge":
                cpu = 86.0 + random.uniform(0.0, 6.0)
                latency = 290.0 + random.uniform(0.0, 95.0)
                error_rate = 3.2 + random.uniform(0.0, 1.5)

            for dep in svc["depends_on"]:
                dep_fault = raw_faults.get(dep)
                if dep_fault in {"bad_deploy", "db_pool_exhaustion", "cpu_spike"}:
                    latency += 280.0 + random.uniform(0.0, 80.0)
                    error_rate += 11.0 + random.uniform(0.0, 4.0)

            status = "healthy"
            if error_rate >= 10.0 or cpu >= 88.0 or memory >= 90.0 or latency >= 600.0:
                status = "critical"
            elif error_rate >= 2.5 or cpu >= 72.0 or latency >= 220.0:
                status = "degraded"

            metrics = {
                "cpu_percent": round(min(cpu, 99.9), 1),
                "memory_percent": round(min(memory, 99.9), 1),
                "latency_ms": round(latency, 1),
                "error_rate_percent": round(min(error_rate, 100.0), 2),
            }
            svc["series"].append({"t": _now_iso(), **metrics})

            snap = {
                "id": sid,
                "name": svc["name"],
                "tier": svc["tier"],
                "depends_on": list(svc["depends_on"]),
                "version": svc["version"],
                "replicas": svc["replicas"],
                "hourly_cost_usd": svc["hourly_cost_usd"],
                "status": status,
                "active_fault": fault,
                "metrics": metrics,
                "series": list(svc["series"]),
                "logs": list(svc["logs"][-8:]),
            }
            snapshots.append(snap)
            self.history.append({"timestamp": _now_iso(), "service_id": sid, **metrics})

        if len(self.history) > 250:
            del self.history[:-250]
        return snapshots

    def inject_fault(self, fault_type: str, service_id: str | None = None) -> dict[str, Any]:
        if fault_type not in FAULT_CATALOG:
            raise ValueError(f"Unsupported fault_type: {fault_type}")

        target_id = service_id or FAULT_CATALOG[fault_type]["default_service"]
        if target_id not in self.services:
            raise ValueError(f"Unknown service_id: {target_id}")

        svc = self.services[target_id]
        svc["active_fault"] = fault_type

        if fault_type == "cpu_spike":
            self._append_log(target_id, f"WARN [{target_id}] Worker thread pool 96% saturated")
            self._append_log(target_id, f"ERROR [{target_id}] Request queue timeout after 750ms")
        elif fault_type == "memory_leak":
            self._append_log(target_id, f"WARN [{target_id}] Old-gen heap usage reached 94%")
            self._append_log(target_id, f"ERROR [{target_id}] GC pause exceeded 480ms; OOM risk")
        elif fault_type == "bad_deploy":
            svc["version"] = "v2.5.0-rc1"
            self._append_log(target_id, f"INFO [{target_id}] Deployed version v2.5.0-rc1")
            self._append_log(target_id, f"ERROR [{target_id}] Unhandled KeyError in /checkout (v2.5.0-rc1)")
            self._append_log("api-gateway", "ERROR [api-gateway] Upstream 502 Bad Gateway from orders-api")
        elif fault_type == "db_pool_exhaustion":
            self._append_log(target_id, f"ERROR [{target_id}] FATAL: remaining connection slots are reserved (100/100)")
            self._append_log("orders-api", "ERROR [orders-api] Timeout waiting for postgres-db connection pool")
            self._append_log("api-gateway", "WARN [api-gateway] Elevated p99 latency > 1100ms on /orders")
        elif fault_type == "traffic_surge":
            self._append_log(target_id, f"WARN [{target_id}] Ingress RPS jumped 3.4x; CPU approaching saturation")
            self._append_log(target_id, f"WARN [{target_id}] Predictive alert: saturation projected in < 4 min")

        out = deepcopy({k: v for k, v in self.services[target_id].items() if k != "series"})
        return out

    def apply_recovery(self, service_id: str, action: str) -> dict[str, Any]:
        if service_id not in self.services:
            raise ValueError(f"Unknown service_id: {service_id}")
        if action not in RECOVERY_ACTIONS:
            raise ValueError(f"Unsupported action: {action}")

        svc = self.services[service_id]
        current_fault = svc["active_fault"]
        action_spec = RECOVERY_ACTIONS[action]

        if action == "scale_replicas":
            svc["replicas"] = min(svc["replicas"] + 2, 6)
            self._append_log(service_id, f"INFO [{service_id}] Scaled replicas to {svc['replicas']}")
        elif action == "rollback_deploy":
            if svc["version"] == "v2.5.0-rc1":
                svc["version"] = "v2.4.1"
            self._append_log(service_id, f"INFO [{service_id}] Rolled back to stable {svc['version']}")
        elif action == "restart_service":
            self._append_log(service_id, f"INFO [{service_id}] Container restarted cleanly")
        elif action == "flush_cache":
            self._append_log(service_id, f"INFO [{service_id}] Flushed stale cache entries")
        elif action == "reset_db_pool":
            self._append_log(service_id, f"INFO [{service_id}] Idle DB connections terminated; pool reset")

        resolved = current_fault is None or current_fault in action_spec["fixes"]
        if resolved:
            svc["active_fault"] = None
            if service_id == "postgres-db":
                self._append_log("orders-api", "INFO [orders-api] DB connection pool healthy again")
            if service_id == "orders-api":
                self._append_log("api-gateway", "INFO [api-gateway] Upstream orders-api returning HTTP 200")
        else:
            self._append_log(
                service_id,
                f"WARN [{service_id}] Action '{action}' executed, but '{current_fault}' persists",
            )

        return {
            "service_id": service_id,
            "action": action,
            "fault_cleared": resolved,
            "remaining_fault": svc["active_fault"],
        }


simulator = CloudServiceSimulator()
