from concurrent.futures import ThreadPoolExecutor

import pytest
from sklearn.ensemble import IsolationForest

from backend.anomaly import AnomalyDetector


def metrics(cpu: float = 20) -> dict[str, float | int]:
    return {
        "cpu_percent": cpu,
        "memory_percent": 42,
        "api_latency_ms": 120,
        "error_rate": 0,
        "request_rate": 0.2,
        "active_connections": 1,
        "restart_count": 0,
    }


def test_detector_reports_warmup_and_uses_threshold_fallback() -> None:
    detector = AnomalyDetector(min_samples=30)
    for _ in range(5):
        result = detector.assess(metrics())
        assert result["status"] == "warming_up"
        assert result["score"] is None
        assert result["anomaly"] is False

    result = detector.assess(metrics(cpu=95))
    assert result["status"] == "warming_up"
    assert result["method"] == "threshold_fallback"
    assert result["anomaly"] is True
    assert result["threshold_reasons"]


def test_isolation_forest_trains_only_after_minimum_baseline() -> None:
    detector = AnomalyDetector(min_samples=10, contamination=0.05)
    for index in range(10):
        result = detector.assess(metrics(cpu=20 + index / 10))
        assert result["status"] == "warming_up"

    result = detector.assess(metrics(cpu=20.5))
    assert result["status"] == "trained"
    assert result["baseline_samples"] == 10
    assert result["score"] is not None

    anomalous = detector.assess(metrics(cpu=95))
    assert anomalous["anomaly"] is True
    assert anomalous["score"] is not None


def test_missing_features_are_not_imputed_or_added_to_the_live_baseline() -> None:
    detector = AnomalyDetector(min_samples=10)
    incomplete = metrics()
    incomplete["restart_count"] = None
    detector.seed_baseline([incomplete])

    result = detector.assess(incomplete)

    assert len(detector._baseline) == 0
    assert result["status"] == "insufficient_data"
    assert result["method"] == "insufficient_data"
    assert result["score"] is None
    assert result["anomaly"] is False
    assert result["missing_features"] == ["restart_count"]


def test_thresholds_use_observed_features_when_other_values_are_missing() -> None:
    detector = AnomalyDetector(min_samples=10)
    incomplete = metrics(cpu=95)
    incomplete["restart_count"] = None

    result = detector.assess(incomplete)

    assert result["status"] == "insufficient_data"
    assert result["anomaly"] is True
    assert result["threshold_reasons"] == ["CPU utilization is at least 85%"]
    assert result["missing_features"] == ["restart_count"]


def test_assess_reuses_fitted_model_when_anomalies_do_not_change_baseline(monkeypatch) -> None:
    detector = AnomalyDetector(min_samples=10)
    detector.seed_baseline([metrics(cpu=30 + index / 10) for index in range(10)])
    original_fit = IsolationForest.fit
    fit_calls = 0

    def counted_fit(model, *args, **kwargs):
        nonlocal fit_calls
        fit_calls += 1
        return original_fit(model, *args, **kwargs)

    monkeypatch.setattr(IsolationForest, "fit", counted_fit)
    anomalous_metrics = metrics(cpu=95)
    first = detector.assess(anomalous_metrics)
    second = detector.assess(anomalous_metrics)
    with ThreadPoolExecutor(max_workers=8) as executor:
        concurrent = list(executor.map(detector.assess, [anomalous_metrics] * 16))

    assert fit_calls == 1
    assert first == second
    assert all(result == first for result in concurrent)


def test_live_detector_rejects_nonfinite_and_out_of_range_values() -> None:
    detector = AnomalyDetector()
    with pytest.raises(ValueError, match="outside its valid range"):
        detector.assess(metrics(cpu=101))
    with pytest.raises(ValueError, match="outside its valid range"):
        detector.assess(metrics(cpu=float("nan")))