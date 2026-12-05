import json

import numpy as np
import pandas as pd
import pytest

from backend.ml import anomaly_detector
from backend.ml.dataset_utils import anomaly_windows, apply_labels, inspect_frame
from backend.ml.download_datasets import _save_immutable, _download
from backend.ml.evaluate import evaluate_model
from backend.ml.preprocess import preprocess
from backend.ml.train import train_model


def test_download_refuses_untrusted_urls_and_does_not_overwrite(tmp_path) -> None:
    with pytest.raises(ValueError):
        _download("https://example.com/data.csv")

    destination = tmp_path / "raw.csv"
    first = _save_immutable(destination, b"timestamp,value\n")
    assert first["size_bytes"] == len(b"timestamp,value\n")
    assert _save_immutable(destination, b"timestamp,value\n")["already_present"] is True
    with pytest.raises(FileExistsError):
        _save_immutable(destination, b"changed")


def test_data_inspection_and_label_windows_are_inclusive(tmp_path) -> None:
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"series.csv": [["2020-01-01 00:01:00", "2020-01-01 00:02:00"]]}))
    timestamps = pd.Series(pd.to_datetime(["2020-01-01 00:00:00", "2020-01-01 00:01:00", "2020-01-01 00:02:00"]))
    labeled = apply_labels(timestamps, anomaly_windows(labels, "series.csv"))
    assert labeled.tolist() == [False, True, True]

    summary = inspect_frame(pd.DataFrame({"timestamp": timestamps, "value": [1.0, None, np.inf]}))
    assert summary["rows"] == 3
    assert summary["missing_values"]["value"] == 1
    assert summary["numeric_summary"]["value"]["invalid_numeric_values"] == 2
    assert summary["duplicate_timestamps"] == 0


def test_preprocessing_keeps_sources_separate_and_excludes_train_anomalies(tmp_path) -> None:
    raw = tmp_path / "raw" / "nab"
    csv_path = raw / "data" / "realAWSCloudwatch" / "ec2_cpu_utilization_5f5533.csv"
    csv_path.parent.mkdir(parents=True)
    timestamps = pd.date_range("2020-01-01", periods=20, freq="5min")
    pd.DataFrame({"timestamp": timestamps, "value": np.arange(20, dtype=float)}).to_csv(csv_path, index=False)
    labels_path = raw / "labels" / "combined_windows.json"
    labels_path.parent.mkdir(parents=True)
    labels_path.write_text(json.dumps({"data/realAWSCloudwatch/ec2_cpu_utilization_5f5533.csv": [
        [timestamps[2].strftime("%Y-%m-%d %H:%M:%S"), timestamps[2].strftime("%Y-%m-%d %H:%M:%S")]
    ]}))
    for dataset_id, relative_path in (
        ("nab_aws_ec2_network_in_5abac7", "data/realAWSCloudwatch/ec2_network_in_5abac7.csv"),
        ("nab_aws_elb_request_count_8c0756", "data/realAWSCloudwatch/elb_request_count_8c0756.csv"),
    ):
        path = raw / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"timestamp": timestamps, "value": np.arange(20, dtype=float)}).to_csv(path, index=False)
        labels = json.loads(labels_path.read_text())
        labels[relative_path] = []
        labels_path.write_text(json.dumps(labels))

    counts = preprocess(tmp_path)
    training = pd.read_csv(tmp_path / "processed" / "nab" / "cpu_train.csv")
    evaluation = pd.read_csv(tmp_path / "processed" / "nab" / "cpu_evaluation.csv")
    assert "is_anomaly" not in training.columns
    assert pd.Timestamp(timestamps[2]) not in pd.to_datetime(training["timestamp"]).tolist()
    assert counts["cpu_train_rows"] == 13
    assert len(evaluation) == 6
    assert (tmp_path / "processed" / "nab" / "nab_aws_ec2_network_in_5abac7.csv").is_file()


def test_training_loading_fallback_and_evaluation_outputs(tmp_path, monkeypatch) -> None:
    training_path = tmp_path / "cpu_train.csv"
    pd.DataFrame(
        {
            "timestamp": pd.date_range("2020-01-01", periods=100, freq="5min"),
            "cpu_percent": np.linspace(20, 45, 100),
        }
    ).to_csv(training_path, index=False)
    model_path = tmp_path / "model.joblib"
    metadata_path = tmp_path / "model.json"
    metadata = train_model(training_path, model_path, metadata_path)
    assert metadata["training_rows"] == 100
    assert metadata["feature_names"] == ["cpu_percent"]

    monkeypatch.setattr(anomaly_detector, "_MODEL_CACHE", {})
    monkeypatch.setattr(anomaly_detector, "_MODEL_ERRORS", {})
    healthy = anomaly_detector.predict_anomaly({"cpu_percent": 30}, model_path=model_path, metadata_path=metadata_path)
    assert healthy["model_status"] == "trained"
    assert healthy["data_source"] == "live"
    assert isinstance(healthy["anomaly_score"], float)
    loaded_model = anomaly_detector.load_model(model_path, metadata_path)
    expected_decision = float(loaded_model.decision_function(pd.DataFrame([{"cpu_percent": 30.0}]))[0])
    assert healthy["model_anomaly"] is (expected_decision < 0)
    assert healthy["anomaly_score"] == pytest.approx(-expected_decision)

    missing = anomaly_detector.predict_anomaly({"active_connections": 5}, model_path=model_path, metadata_path=metadata_path)
    assert missing["model_status"] == "missing_features"
    assert missing["missing_features"] == ["cpu_percent"]
    fallback = anomaly_detector.predict_anomaly({"cpu_percent": 95}, model_path=tmp_path / "missing.joblib")
    assert fallback["model_status"] == "unavailable"
    assert fallback["is_anomaly"] is True
    corrupt_path = tmp_path / "corrupt.joblib"
    corrupt_path.write_bytes(b"not-a-joblib-model")
    corrupt_metadata = tmp_path / "corrupt.json"
    corrupt_metadata.write_text(json.dumps({"feature_names": ["cpu_percent"]}))
    corrupt = anomaly_detector.predict_anomaly(
        {"cpu_percent": 50},
        model_path=corrupt_path,
        metadata_path=corrupt_metadata,
    )
    assert corrupt["model_status"] == "unavailable"
    with pytest.raises(ValueError):
        anomaly_detector.predict_anomaly({"cpu_percent": float("nan")}, model_path=model_path, metadata_path=metadata_path)
    with pytest.raises(ValueError):
        anomaly_detector.predict_anomaly({"cpu_percent": 101}, model_path=model_path, metadata_path=metadata_path)

    evaluation_path = tmp_path / "cpu_eval.csv"
    evaluation_frame = pd.DataFrame(
        {
            "timestamp": pd.date_range("2020-01-02", periods=40, freq="5min"),
            "cpu_percent": [30.0] * 38 + [95.0, 98.0],
            "is_anomaly": [0] * 38 + [1, 1],
        }
    )
    evaluation_frame.to_csv(evaluation_path, index=False)
    report = evaluate_model(model_path, evaluation_path, tmp_path / "reports", training_path)
    assert report["evaluation_type"] == "public_real_dataset"
    assert report["evaluation_rows"] == 40
    assert 0.0 <= report["precision"] <= 1.0
    assert 0.0 <= report["recall"] <= 1.0
    assert (tmp_path / "reports" / "evaluation_report.json").is_file()
    assert (tmp_path / "reports" / "classification_report.txt").is_file()
    assert (tmp_path / "reports" / "confusion_matrix.png").is_file()
    comparison = pd.read_csv(tmp_path / "reports" / "model_comparison.csv")
    assert comparison.iloc[0]["model"] == "IsolationForest"

    overlapping_path = tmp_path / "overlapping.csv"
    evaluation_frame["timestamp"] = pd.date_range("2020-01-01", periods=40, freq="5min")
    evaluation_frame.to_csv(overlapping_path, index=False)
    with pytest.raises(ValueError, match="overlap"):
        evaluate_model(model_path, overlapping_path, tmp_path / "overlap-reports", training_path)


def test_model_cache_reloads_and_rejects_mismatched_metadata(tmp_path, monkeypatch) -> None:
    training_path = tmp_path / "cpu_train.csv"
    pd.DataFrame(
        {
            "timestamp": pd.date_range("2020-01-01", periods=30, freq="5min"),
            "cpu_percent": np.linspace(20, 45, 30),
        }
    ).to_csv(training_path, index=False)
    model_path = tmp_path / "model.joblib"
    metadata_path = tmp_path / "model.json"
    train_model(training_path, model_path, metadata_path)
    monkeypatch.setattr(anomaly_detector, "_MODEL_CACHE", {})
    monkeypatch.setattr(anomaly_detector, "_MODEL_ERRORS", {})

    assert anomaly_detector.load_model(model_path, metadata_path) is not None
    metadata = json.loads(metadata_path.read_text())
    metadata["feature_names"] = ["memory_percent"]
    metadata_path.write_text(json.dumps(metadata))

    assert anomaly_detector.load_model(model_path, metadata_path) is None
    assert "feature names do not match" in anomaly_detector._MODEL_ERRORS[model_path.resolve()]
