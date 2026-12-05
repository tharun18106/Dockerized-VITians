from datetime import datetime, timedelta, timezone

from backend.adaptive import (
    AdaptiveDriftMonitor,
    build_normal_observation_profiles,
    build_reviewed_nonincident_profiles,
)


def test_adwin_reports_distribution_shift_without_classifying_failure() -> None:
    monitor = AdaptiveDriftMonitor()
    start = datetime.now(timezone.utc)
    signals = []
    for index in range(500):
        signal = monitor.observe(
            service_id="orders",
            host_id="host-a",
            scope="service",
            metric_name="cpu_utilization",
            unit="%",
            timestamp=start + timedelta(seconds=index),
            value=10 if index < 250 else 80,
            source="test-observation",
            valid=True,
        )
        if signal:
            signals.append(signal)
    assert signals
    assert signals[0].metric_name == "cpu_utilization"
    assert signals[0].scope == "service"
    assert signals[0].previous_estimate < signals[0].current_estimate
    assert signals[0].window_width > 0


def test_adwin_ignores_missing_invalid_and_out_of_order_observations() -> None:
    monitor = AdaptiveDriftMonitor()
    timestamp = datetime.now(timezone.utc)
    kwargs = {
        "service_id": "orders",
        "host_id": "host-a",
        "scope": "host",
        "metric_name": "cpu_utilization",
        "unit": "%",
        "source": "test-observation",
    }
    assert monitor.observe(**kwargs, timestamp=timestamp, value=None, valid=True) is None
    assert monitor.observe(**kwargs, timestamp=timestamp, value=20, valid=False) is None
    assert monitor.stream_count == 0
    monitor.observe(**kwargs, timestamp=timestamp, value=20, valid=True)
    assert monitor.observe(**kwargs, timestamp=timestamp, value=20, valid=True) is None
    assert monitor.observe(
        **kwargs,
        timestamp=timestamp - timedelta(seconds=1),
        value=90,
        valid=True,
    ) is None
    assert monitor.stream_count == 1


def test_adwin_stream_identity_separates_scope_and_source() -> None:
    monitor = AdaptiveDriftMonitor()
    timestamp = datetime.now(timezone.utc)
    sample = {
        "service_id": "orders",
        "host_id": "host-a",
        "scope": "host",
        "metric_name": "cpu_utilization",
        "unit": "%",
        "timestamp": timestamp,
        "value": 20,
        "source": "prometheus",
        "valid": True,
    }

    monitor.observe(**sample)
    monitor.observe(**{**sample, "scope": "container"})
    monitor.observe(**{**sample, "source": "system"})

    assert monitor.stream_count == 3


def test_adwin_rejects_out_of_range_normalized_metrics() -> None:
    monitor = AdaptiveDriftMonitor()
    timestamp = datetime.now(timezone.utc)
    common = {
        "service_id": "orders",
        "host_id": "host-a",
        "scope": "service",
        "metric_name": "cpu_utilization",
        "timestamp": timestamp,
        "source": "prometheus",
        "valid": True,
    }

    assert monitor.observe(**common, unit="%", value=101) is None
    assert monitor.observe(
        **{**common, "metric_name": "request_rate"},
        unit="requests/s",
        value=-1,
    ) is None
    assert monitor.stream_count == 0


def _example(index: int, now: datetime, **overrides):
    example = {
        "feedback_id": index,
        "classification": "false_positive",
        "service_id": "orders",
        "host_id": "host-a",
        "scope": "host",
        "metric_name": "cpu_utilization",
        "unit": "%",
        "data_source": "prometheus",
        "value": float(index),
        "timestamp": now - timedelta(seconds=25 - index),
        "observation_status": "on_time",
        "collection_interval_seconds": 30,
        "workload_profile": "unclassified",
    }
    example.update(overrides)
    return example


def test_baseline_profiles_require_human_reviewed_valid_normal_examples() -> None:
    now = datetime.now(timezone.utc)
    examples = [_example(index, now) for index in range(20)]
    examples.append(_example(21, now, classification="true_positive"))
    examples.append(_example(22, now, value=float("nan")))
    examples.append(_example(23, now, timestamp=now + timedelta(seconds=1)))
    profiles, feedback_ids = build_reviewed_nonincident_profiles(examples)
    profile = profiles["orders/host-a/host/prometheus/cpu_utilization/%/unclassified"]
    assert profile["sample_count"] == 20
    assert profile["rolling_window_size"] == 20
    assert profile["median"] == 9.5
    assert profile["median_absolute_deviation"] == 5.0
    assert profile["ewma"] is not None
    assert profile["scope"] == "host"
    assert profile["data_source"] == "prometheus"
    assert profile["freshness"] == "fresh"
    assert feedback_ids == list(range(20))

    insufficient, _ = build_reviewed_nonincident_profiles(examples[:19])
    assert insufficient == {}


def test_profiles_exclude_stale_invalid_and_synthetic_examples() -> None:
    now = datetime.now(timezone.utc)
    examples = [
        _example(
            index,
            now,
            data_source="synthetic" if index % 2 else "prometheus",
            value=float("nan") if index == 2 else float(index),
            observation_status="stale" if index == 4 else "on_time",
        )
        for index in range(20)
    ]

    profiles, feedback_ids = build_reviewed_nonincident_profiles(examples)

    assert profiles == {}
    assert feedback_ids == []


def test_profiles_keep_source_scope_and_workload_separate() -> None:
    now = datetime.now(timezone.utc)
    examples = []
    for workload, scope in (("normal", "host"), ("load-test", "container")):
        for index in range(20):
            examples.append(
                _example(
                    len(examples),
                    now,
                    scope=scope,
                    timestamp=now - timedelta(seconds=20 - index),
                    workload_profile=workload,
                )
            )

    profiles, feedback_ids = build_reviewed_nonincident_profiles(examples)

    assert len(profiles) == 2
    assert len(feedback_ids) == 40
    assert {
        (profile["scope"], profile["workload_profile"])
        for profile in profiles.values()
    } == {("host", "normal"), ("container", "load-test")}


def test_profile_freshness_uses_latest_reviewed_observation() -> None:
    old = datetime.now(timezone.utc) - timedelta(hours=2)
    examples = [_example(index, old) for index in range(20)]

    profiles, _ = build_reviewed_nonincident_profiles(examples)

    assert profiles == {}


def _normal_obs(index: int, now: datetime, **overrides):
    item = {
        "observation_id": index + 1,
        "service_id": "order-api",
        "host_id": "local-windows-dev",
        "scope": "service",
        "metric_name": "api_response_latency_ms",
        "unit": "ms",
        "data_source": "prometheus",
        "value": 10.0 + index,
        "timestamp": now - timedelta(seconds=25 - index),
        "observation_status": "on_time",
        "collection_interval_seconds": 30,
        "workload_profile": "steady",
        "incident_confirmed": False,
        "advisory_anomaly": False,
    }
    item.update(overrides)
    return item


def test_normal_observation_profiles_compute_robust_stats_and_exclude_contamination() -> None:
    now = datetime.now(timezone.utc)
    observations = [_normal_obs(i, now) for i in range(25)]
    # Contaminate with missing, stale, incident-confirmed, unverified anomaly, and synthetic
    observations.append(_normal_obs(100, now, value=None))
    observations.append(_normal_obs(101, now, observation_status="delayed"))
    observations.append(_normal_obs(102, now, incident_confirmed=True, value=999.0))
    observations.append(_normal_obs(103, now, advisory_anomaly=True, value=888.0))
    observations.append(_normal_obs(104, now, data_source="synthetic", value=777.0))

    profiles, used_ids = build_normal_observation_profiles(observations)
    key = "order-api/local-windows-dev/service/prometheus/api_response_latency_ms/ms/steady"
    assert key in profiles
    profile = profiles[key]
    assert profile["sample_count"] == 25
    assert profile["median"] == 22.0
    assert profile["median_absolute_deviation"] == 6.0
    assert profile["ewma"] is not None
    assert profile["confidence"] == "low"
    assert profile["freshness"] == "fresh"
    assert profile["workload_profile"] == "steady"
    assert len(used_ids) == 25
    assert all(uid <= 25 for uid in used_ids)


def test_adwin_stable_distribution_emits_no_drift() -> None:
    monitor = AdaptiveDriftMonitor()
    start = datetime.now(timezone.utc)
    signals = []
    for index in range(300):
        signal = monitor.observe(
            service_id="orders",
            host_id="host-a",
            scope="service",
            metric_name="cpu_utilization",
            unit="%",
            timestamp=start + timedelta(seconds=index),
            value=25.0 + (index % 3) * 0.1,
            source="synthetic-test",
            valid=True,
        )
        if signal:
            signals.append(signal)
    assert signals == []


def test_adwin_gradual_distribution_change_emits_drift() -> None:
    monitor = AdaptiveDriftMonitor()
    start = datetime.now(timezone.utc)
    signals = []
    for index in range(400):
        value = 20.0 if index < 150 else min(80.0, 20.0 + (index - 150) * 0.4)
        signal = monitor.observe(
            service_id="orders",
            host_id="host-a",
            scope="service",
            metric_name="cpu_utilization",
            unit="%",
            timestamp=start + timedelta(seconds=index),
            value=value,
            source="synthetic-test",
            valid=True,
        )
        if signal:
            signals.append(signal)
    assert len(signals) >= 1
    assert signals[0].previous_estimate < signals[0].current_estimate
