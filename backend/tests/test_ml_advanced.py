import numpy as np
import pandas as pd

from backend.ml.advanced_pipeline import (
    _metrics,
    _score_candidate,
    _stateful_predictions,
    chronological_splits,
)
from backend.ml.features import engineer_cpu_features


def test_cpu_features_are_causal_and_derive_context_only_from_past() -> None:
    values = pd.Series(np.linspace(35, 55, 100))
    changed = values.copy()
    changed.iloc[-1] = 99
    original_features = engineer_cpu_features(values)
    changed_features = engineer_cpu_features(changed)
    pd.testing.assert_frame_equal(original_features.iloc[:-1], changed_features.iloc[:-1])
    assert {
        "cpu_current",
        "cpu_lag_1",
        "cpu_lag_10",
        "cpu_mean_20",
        "cpu_std_60",
        "cpu_median_20",
        "cpu_robust_zscore_20",
        "cpu_consecutive_increases",
        "cpu_spike_indicator",
    }.issubset(original_features.columns)
    assert original_features.iloc[0].isna().any()


def test_chronological_splits_are_disjoint_and_validation_can_be_empty_of_anomalies() -> None:
    frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2020-01-01", periods=1000, freq="5min"),
            "cpu_percent": np.linspace(20, 60, 1000),
            "is_anomaly": [0] * 500 + [1] * 100 + [0] * 400,
        }
    )
    splits = chronological_splits(frame)
    assert [len(splits[name]) for name in ("train", "calibration", "validation", "test")] == [500, 100, 100, 300]
    assert splits["calibration"].timestamp.max() < splits["validation"].timestamp.min()
    assert splits["validation"].timestamp.max() < splits["test"].timestamp.min()
    assert int(splits["validation"].is_anomaly.sum()) == 0


def test_stateful_detection_requires_persistence_and_hysteresis_to_resolve() -> None:
    scores = np.array([0, 2, 0, 2, 2, 0, 0, 0], dtype=float)
    flags, severities = _stateful_predictions(
        scores,
        upper_threshold=1,
        lower_threshold=0.5,
        persistence=2,
        window=3,
        resolve_after=3,
        cpu_values=np.array([40, 40, 40, 40, 40, 40, 40, 40]),
    )
    assert flags.tolist() == [0, 0, 0, 1, 1, 1, 1, 0]
    assert severities[3:7] == ["MEDIUM", "MEDIUM", "MEDIUM", "MEDIUM"]
    assert _stateful_predictions(
        np.array([2.0, 2.0]),
        upper_threshold=1,
        lower_threshold=0.5,
        cpu_values=np.array([90, 90]),
    )[1][-1] == "HIGH"


def test_candidate_scoring_respects_requested_source_indices() -> None:
    source = pd.Series(np.linspace(20, 60, 100))
    features = engineer_cpu_features(source)
    candidate = {
        "feature_group": "basic",
        "score": lambda samples: samples["cpu_current"].to_numpy(),
    }
    indices = np.arange(60, 80)
    rows, scores = _score_candidate(candidate, features, indices)
    assert len(rows) == len(scores) == 20
    assert rows.tolist() == indices.tolist()
    np.testing.assert_allclose(scores, source.iloc[indices].to_numpy())


def test_validation_without_anomalies_does_not_claim_recall() -> None:
    metrics = _metrics(np.zeros(10, dtype=int), np.array([0, 0, 0, 0, 0, 0, 0, 0, 0, 1]))
    assert metrics["false_positive_rate"] == 0.1
    assert metrics["recall"] is None
    assert metrics["f1_score"] is None
