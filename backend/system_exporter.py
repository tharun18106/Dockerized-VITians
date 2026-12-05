"""Prometheus exporter for real psutil observations in its runtime environment."""

import os
import socket
from pathlib import Path
from threading import Lock
from typing import Any

import psutil
from fastapi import FastAPI
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest


SERVICE_ID = "sentinel-host"
HOST_ID = os.getenv("SENTINEL_HOST_ID", socket.gethostname())
METRICS_SCOPE = os.getenv("SENTINEL_METRICS_SCOPE", "host" if os.name == "nt" else "container")
LABELS = ("service_id", "host_id", "scope")
cpu_utilization = Gauge("sentinel_host_cpu_utilization_percent", "Observed CPU utilization percentage in the exporter runtime", LABELS)
memory_utilization = Gauge("sentinel_host_memory_utilization_percent", "Observed memory utilization percentage in the exporter runtime", LABELS)
disk_utilization = Gauge("sentinel_host_disk_utilization_percent", "Observed root filesystem utilization percentage in the exporter runtime", LABELS)
disk_read_bytes = Counter("sentinel_host_disk_read_bytes", "Observed cumulative disk read bytes", LABELS)
disk_write_bytes = Counter("sentinel_host_disk_write_bytes", "Observed cumulative disk write bytes", LABELS)
network_receive_bytes = Counter("sentinel_host_network_receive_bytes", "Observed cumulative network receive bytes", LABELS)
network_transmit_bytes = Counter("sentinel_host_network_transmit_bytes", "Observed cumulative network transmit bytes", LABELS)


class SystemMetrics:
    def __init__(self) -> None:
        self._lock = Lock()
        self._previous: dict[str, int] = {}
        self._labels = {"service_id": SERVICE_ID, "host_id": HOST_ID, "scope": METRICS_SCOPE}

    def collect(self) -> None:
        with self._lock:
            cpu_utilization.labels(**self._labels).set(psutil.cpu_percent(interval=None))
            memory_utilization.labels(**self._labels).set(psutil.virtual_memory().percent)
            disk_path = Path(os.getenv("SENTINEL_DISK_PATH", "/"))
            disk_utilization.labels(**self._labels).set(psutil.disk_usage(str(disk_path)).percent)

            disk = psutil.disk_io_counters()
            network = psutil.net_io_counters()
            counters: dict[str, tuple[int, Counter]] = {}
            if disk is not None:
                counters["disk_read"] = (int(disk.read_bytes), disk_read_bytes)
                counters["disk_write"] = (int(disk.write_bytes), disk_write_bytes)
            if network is not None:
                counters["network_receive"] = (int(network.bytes_recv), network_receive_bytes)
                counters["network_transmit"] = (int(network.bytes_sent), network_transmit_bytes)
            for name, (current, metric) in counters.items():
                previous = self._previous.get(name)
                delta = current if previous is None or current < previous else current - previous
                metric.labels(**self._labels).inc(delta)
                self._previous[name] = current


system_metrics = SystemMetrics()
app = FastAPI(title="Sentinel System Metrics Exporter", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "scope": METRICS_SCOPE}


@app.get("/metrics")
def metrics() -> Response:
    system_metrics.collect()
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
