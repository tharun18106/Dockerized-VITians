import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
import socket
from typing import Any

import psutil
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import create_engine, text

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("sentinel.order_api")
app = FastAPI(title="Sentinel Demo Order API", version="1.0.0")
SERVICE_ID = "order-api"
HOST_ID = os.getenv("SENTINEL_HOST_ID", socket.gethostname())
METRICS_SCOPE = "service"
REQUESTS = Counter(
    "sentinel_http_requests",
    "Order API request count",
    ("service_id", "host_id", "scope", "method", "route", "status_code"),
)
REQUEST_DURATION = Histogram(
    "sentinel_http_request_duration_seconds",
    "Order API request duration in seconds",
    ("service_id", "host_id", "scope", "method", "route"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
ACTIVE_REQUESTS = Gauge(
    "sentinel_http_active_requests",
    "Current in-flight Order API requests",
    ("service_id", "host_id", "scope"),
)

_lock = threading.Lock()
_state: dict[str, Any] = {"scenario": None, "expires_at": 0.0, "memory": None}
_requests: deque[tuple[float, int, float]] = deque(maxlen=2000)
_events: deque[dict[str, Any]] = deque(maxlen=200)
_active_requests = 0
DATABASE_URL = os.getenv("DATABASE_URL", "")
database_engine = create_engine(DATABASE_URL, pool_pre_ping=True) if DATABASE_URL else None


class SimulationRequest(BaseModel):
    scenario: str = Field(pattern="^(cpu|memory|api-failure|latency|database-failure)$")
    duration_seconds: int = Field(default=8, ge=1, le=10)


def _record(event: str, **details: Any) -> None:
    entry = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event, **details}
    _events.append(entry)
    logger.info("%s", json.dumps(entry, default=str))


def _clear_expired() -> None:
    with _lock:
        if _state["scenario"] and time.monotonic() >= _state["expires_at"]:
            _state.update(scenario=None, expires_at=0.0, memory=None)


def _cpu_worker(until: float) -> None:
    while time.monotonic() < until:
        sum(value * value for value in range(12000))


def _database_healthy() -> bool:
    if database_engine is None:
        return True
    try:
        with database_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@app.middleware("http")
async def measure_order_requests(request, call_next):
    global _active_requests
    monitored = request.url.path == "/api/orders"
    if monitored:
        _active_requests += 1
        ACTIVE_REQUESTS.labels(SERVICE_ID, HOST_ID, METRICS_SCOPE).inc()
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        response = JSONResponse({"detail": "Order API request failed"}, status_code=500)
    elapsed_ms = (time.perf_counter() - started) * 1000
    if monitored:
        _active_requests = max(0, _active_requests - 1)
        ACTIVE_REQUESTS.labels(SERVICE_ID, HOST_ID, METRICS_SCOPE).dec()
        _requests.append((time.time(), response.status_code, elapsed_ms))
        REQUESTS.labels(
            SERVICE_ID, HOST_ID, METRICS_SCOPE, request.method, "/api/orders", str(response.status_code)
        ).inc()
        REQUEST_DURATION.labels(
            SERVICE_ID, HOST_ID, METRICS_SCOPE, request.method, "/api/orders"
        ).observe(elapsed_ms / 1000)
        if response.status_code >= 500:
            _record("request_error", path=request.url.path, status=response.status_code, latency_ms=round(elapsed_ms, 2))
    return response


@app.get("/health")
def health() -> dict[str, Any]:
    _clear_expired()
    with _lock:
        scenario = _state["scenario"]
    database_ok = _database_healthy() and scenario != "database-failure"
    return {
        "status": "healthy" if database_ok and scenario not in {"api-failure"} else "degraded",
        "service": "order-api",
        "database": "healthy" if database_ok else "unavailable",
        "active_simulation": scenario,
    }


@app.get("/api/orders")
def list_orders() -> dict[str, Any]:
    _clear_expired()
    with _lock:
        scenario = _state["scenario"]
    if scenario == "api-failure":
        raise HTTPException(status_code=503, detail="Controlled local API failure is active")
    if scenario == "database-failure":
        raise HTTPException(status_code=503, detail="Controlled database failure is active")
    if scenario == "latency":
        time.sleep(1.25)
    return {"orders": [], "source": "demo-api", "observed_at": datetime.now(timezone.utc).isoformat()}


@app.get("/api/metrics")
def metrics() -> dict[str, Any]:
    _clear_expired()
    now = time.time()
    recent = [item for item in _requests if now - item[0] <= 60]
    avg_latency = sum(item[2] for item in recent) / len(recent) if recent else None
    error_rate = sum(item[1] >= 500 for item in recent) / len(recent) * 100 if recent else None
    with _lock:
        scenario = _state["scenario"]
    return {
        "cpu_percent": psutil.cpu_percent(interval=None),
        "memory_percent": psutil.virtual_memory().percent,
        "api_latency_ms": avg_latency,
        "error_rate": error_rate,
        "request_rate": len(recent) / 60 if recent else None,
        "active_connections": _active_requests,
        "active_simulation": scenario,
    }


@app.get("/metrics")
def prometheus_metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/admin/simulate")
def simulate(payload: SimulationRequest) -> dict[str, Any]:
    if os.getenv("SENTINEL_ENABLE_SIMULATION", "false").lower() != "true":
        raise HTTPException(status_code=403, detail="Failure simulations are disabled in this environment")
    now = time.monotonic()
    until = now + payload.duration_seconds
    with _lock:
        if _state["scenario"] and now < _state["expires_at"]:
            raise HTTPException(status_code=409, detail="A failure simulation is already active")
        memory = bytearray(96 * 1024 * 1024) if payload.scenario == "memory" else None
        _state.update(scenario=payload.scenario, expires_at=until, memory=memory)
    if payload.scenario == "cpu":
        threading.Thread(target=_cpu_worker, args=(until,), daemon=True).start()
    _record("simulation_started", scenario=payload.scenario, duration_seconds=payload.duration_seconds)
    return {"scenario": payload.scenario, "status": "active", "duration_seconds": payload.duration_seconds}


@app.get("/logs")
def logs(limit: int = 50) -> list[dict[str, Any]]:
    return list(_events)[-max(1, min(limit, 200)):]