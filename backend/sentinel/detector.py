from __future__ import annotations

from collections import deque
import statistics
from typing import Any


class AnomalyDetector:
    """Statistical Z-score + threshold anomaly detector that filters normal jitter."""

    def __init__(self, window_size: int = 12) -> None:
        self.baselines: dict[str, dict[str, deque[float]]] = {}
        self.window_size = window_size

    def _update_and_score(self, service_id: str, metric_name: str, value: float) -> float:
        svc_hist = self.baselines.setdefault(
            service_id,
            {
                "cpu_percent": deque(maxlen=self.window_size),
                "memory_percent": deque(maxlen=self.window_size),
                "latency_ms": deque(maxlen=self.window_size),
                "error_rate_percent": deque(maxlen=self.window_size),
            },
        )
        series = svc_hist[metric_name]
        z_score = 0.0
        if len(series) >= 4:
            mean = statistics.mean(series)
            stdev = max(statistics.pstdev(series), 1.0)
            z_score = (value - mean) / stdev
        # Only pollute baseline with healthy samples so incidents stay anomalous
        if value < 75.0 or metric_name == "latency_ms" and value < 200.0:
            series.append(value)
        return round(z_score, 2)

    def detect(self, telemetry: list[dict[str, Any]]) -> list[dict[str, Any]]:
        anomalies: list[dict[str, Any]] = []
        for svc in telemetry:
            sid = svc["id"]
            m = svc["metrics"]

            z_cpu = self._update_and_score(sid, "cpu_percent", m["cpu_percent"])
            z_mem = self._update_and_score(sid, "memory_percent", m["memory_percent"])
            z_lat = self._update_and_score(sid, "latency_ms", m["latency_ms"])
            z_err = self._update_and_score(sid, "error_rate_percent", m["error_rate_percent"])

            reasons: list[str] = []
            if m["cpu_percent"] >= 85.0 or z_cpu >= 3.2:
                reasons.append(f"CPU {m['cpu_percent']}% (z={z_cpu})")
            if m["memory_percent"] >= 88.0 or z_mem >= 3.2:
                reasons.append(f"Memory {m['memory_percent']}% (z={z_mem})")
            if m["latency_ms"] >= 250.0 or z_lat >= 3.5:
                reasons.append(f"Latency {m['latency_ms']}ms (z={z_lat})")
            if m["error_rate_percent"] >= 4.0 or z_err >= 3.5:
                reasons.append(f"Error rate {m['error_rate_percent']}% (z={z_err})")

            if reasons:
                anomalies.append(
                    {
                        "service_id": sid,
                        "service_name": svc["name"],
                        "status": svc["status"],
                        "severity": "critical" if svc["status"] == "critical" else "warning",
                        "reasons": reasons,
                        "metrics": m,
                    }
                )
        return anomalies


detector = AnomalyDetector()

