import numpy as np

from backend.ml.walk_forward import (
    _metrics,
    _threshold_for_validation,
    _walk_forward_boundaries,
)


def test_walk_forward_assessment_periods_are_identical_and_strictly_chronological() -> None:
    folds = _walk_forward_boundaries(1000)
    assert len(folds) == 6
    for fold in folds:
        train_start, train_end = fold["training"]
        validation_start, validation_end = fold["validation"]
        assessment_start, assessment_end = fold["assessment"]
        assert train_start == 0
        assert train_end == validation_start
        assert validation_end == assessment_start
        assert train_end < validation_end < assessment_end
        assert validation_end - validation_start == 100
        assert assessment_end - assessment_start == 100
    assert folds[0]["assessment"] == (400, 500)
    assert folds[-1]["assessment"] == (900, 1000)


def test_validation_threshold_uses_validation_labels_when_positives_exist() -> None:
    scores = np.array([0.0, 0.1, 0.2, 0.8, 0.9, 1.0])
    labels = np.array([0, 0, 0, 1, 1, 1])
    cpu = np.full(len(scores), 40.0)
    upper, lower, method, metrics = _threshold_for_validation(scores, labels, cpu)
    assert "maximum validation F1" in method
    assert lower == 1.0
    assert upper <= 0.8
    assert metrics["f1_score"] is not None


def test_no_positive_validation_uses_only_validation_score_quantile() -> None:
    scores = np.arange(100, dtype=float)
    labels = np.zeros(100, dtype=np.int8)
    cpu = np.full(100, 40.0)
    upper, lower, method, metrics = _threshold_for_validation(scores, labels, cpu)
    assert "99th percentile" in method
    assert upper == 99.0
    assert lower == 90.0
    assert metrics["recall"] is None
    assert metrics["f1_score"] is None


def test_metrics_report_pr_auc_only_when_binary_classes_are_present() -> None:
    no_positives = _metrics(np.zeros(4, dtype=np.int8), np.array([0, 0, 1, 0]), np.arange(4, dtype=float))
    with_positives = _metrics(
        np.array([0, 0, 1, 1], dtype=np.int8),
        np.array([0, 1, 1, 0], dtype=np.int8),
        np.array([0.1, 0.4, 0.9, 0.8]),
    )
    assert no_positives["average_precision"] is None
    assert no_positives["recall"] is None
    assert no_positives["accuracy"] == 0.75
    assert 0.0 <= with_positives["average_precision"] <= 1.0
    assert with_positives["anomaly_prevalence"] == 0.5
