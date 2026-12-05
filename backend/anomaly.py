from collections import deque
from math import isfinite
from threading import RLock
from typing import Any

import numpy as np
from sklearn.ensemble import IsolationForest

FEATURES = (
    "cpu_percent",
    "memory_percent",
    "api_latency_ms",
    "error_rate",
    "request_rate",
    "active_connections",
    "restart_count",
)
BASELINE_WINDOW = 1000
FEATURE_RANGES = {
    "cpu_percent": (0.0, 100.0),
    "memory_percent": (0.0, 100.0),
    "api_latency_ms": (0.0, float("inf")),
    "error_rate": (0.0, 100.0),
    "request_rate": (0.0, float("inf")),
    "active_connections": (0.0, float("inf")),
    "restart_count": (0.0, float("inf")),
}


class AnomalyDetector:
    def __init__(self, min_samples: int = 30, contamination: float = 0.05) -> None:
        self.min_samples = min(max(10, min_samples), BASELINE_WINDOW)
        self.contamination = min(max(contamination, 0.001), 0.25)
        self._baseline: deque[list[float]] = deque(maxlen=BASELINE_WINDOW)
        self._model: IsolationForest | None = None
        self._baseline_revision = 0
        self._model_revision = -1
        self._lock = RLock()

    def seed_baseline(self, samples: list[dict[str, float | int | None]]) -> None:
        with self._lock:
            for sample in samples[-BASELINE_WINDOW:]:
                values = self._normalize(sample)
                if values is None:
                    continue
                self._baseline.append(values)
                self._baseline_revision += 1

    def assess(self, metrics: dict[str, float | int | None]) -> dict[str, Any]:
        with self._lock:
            return self._assess(metrics)

    @staticmethod
    def _normalize(metrics: dict[str, float | int | None]) -> list[float] | None:
        if not isinstance(metrics, dict):
            raise ValueError("metrics must be an object")
        normalized: list[float] = []
        missing = False
        for name in FEATURES:
            value = metrics.get(name)
            if value is None:
                missing = True
                normalized.append(0.0)
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} must be a finite number or null")
            number = float(value)
            low, high = FEATURE_RANGES[name]
            if not isfinite(number) or not low <= number <= high:
                raise ValueError(f"{name} is outside its valid range")
            normalized.append(number)
        return None if missing else normalized

    def _assess(self, metrics: dict[str, float | int | None]) -> dict[str, Any]:
        observed = {
            name: self._normalize_value(name, metrics.get(name))
            for name in FEATURES
            if metrics.get(name) is not None
        }
        missing_features = [name for name in FEATURES if name not in observed]
        values = [observed[name] for name in FEATURES] if not missing_features else None
        threshold_reasons = []
        if observed.get("cpu_percent", 0) >= 85:
            threshold_reasons.append("CPU utilization is at least 85%")
        if observed.get("memory_percent", 0) >= 90:
            threshold_reasons.append("Memory utilization is at least 90%")
        if observed.get("api_latency_ms", 0) >= 2000:
            threshold_reasons.append("API latency is at least 2000 ms")
        if observed.get("error_rate", 0) >= 5:
            threshold_reasons.append("HTTP 5xx rate is at least 5%")
        if observed.get("restart_count", 0) >= 3:
            threshold_reasons.append("Container restart count is at least 3")

        if values is not None and len(self._baseline) >= self.min_samples and (
            self._model is None or self._model_revision != self._baseline_revision
        ):
            self._model = IsolationForest(
                contamination=self.contamination,
                n_estimators=100,
                random_state=17,
            ).fit(np.asarray(self._baseline))
            self._model_revision = self._baseline_revision

        if values is None:
            anomaly = bool(threshold_reasons)
            result = {
                "anomaly": anomaly,
                "score": None,
                "method": "threshold_fallback" if threshold_reasons else "insufficient_data",
                "status": "insufficient_data",
                "baseline_samples": len(self._baseline),
                "required_baseline_samples": self.min_samples,
                "threshold_reasons": threshold_reasons,
                "missing_features": missing_features,
            }
        elif self._model is None:
            anomaly = bool(threshold_reasons)
            result = {
                "anomaly": anomaly,
                "score": None,
                "method": "threshold_fallback" if anomaly else "warmup_thresholds",
                "status": "warming_up",
                "baseline_samples": len(self._baseline),
                "required_baseline_samples": self.min_samples,
                "threshold_reasons": threshold_reasons,
                "missing_features": [],
            }
        else:
            decision = float(self._model.decision_function([values])[0])
            score = -decision
            anomaly = bool(decision < 0 or threshold_reasons)
            result = {
                "anomaly": anomaly,
                "score": score,
                "method": "isolation_forest" if not threshold_reasons else "isolation_forest+threshold",
                "status": "trained",
                "baseline_samples": len(self._baseline),
                "required_baseline_samples": self.min_samples,
                "threshold_reasons": threshold_reasons,
                "missing_features": [],
            }

        if values is not None and not threshold_reasons and not result["anomaly"]:
            self._baseline.append(values)
            self._baseline_revision += 1
        return result

    @staticmethod
    def _normalize_value(name: str, value: float | int | None) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a finite number or null")
        number = float(value)
        low, high = FEATURE_RANGES[name]
        if not isfinite(number) or not low <= number <= high:
            raise ValueError(f"{name} is outside its valid range")
        return number