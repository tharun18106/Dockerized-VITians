"""Train the reproducible public-data Isolation Forest model."""

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .paths import DATA_ROOT, MODEL_METADATA_PATH, MODEL_PATH, PROCESSED_ROOT

FEATURES = ["cpu_percent"]
RANDOM_STATE = 17
DEFAULT_CONTAMINATION = 0.02


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def train_model(
    training_path: Path = PROCESSED_ROOT / "nab" / "cpu_train.csv",
    model_path: Path = MODEL_PATH,
    metadata_path: Path = MODEL_METADATA_PATH,
    contamination: float = DEFAULT_CONTAMINATION,
    force: bool = False,
) -> dict[str, object]:
    if not 0.001 <= contamination <= 0.25:
        raise ValueError("contamination must be between 0.001 and 0.25")
    if not training_path.is_file():
        raise FileNotFoundError(f"Training file does not exist: {training_path}")
    if not force and (model_path.exists() or metadata_path.exists()):
        raise FileExistsError(
            "Refusing to overwrite an existing model or metadata file; pass --force only after backing it up."
        )

    training = pd.read_csv(training_path)
    if not set(FEATURES).issubset(training.columns):
        raise ValueError(f"Training CSV must contain features {FEATURES}")
    if "is_anomaly" in training.columns:
        raise ValueError("Training input must not contain evaluation labels")

    values = training[FEATURES].apply(pd.to_numeric, errors="coerce")
    if values.isna().any().any() or not np.isfinite(values.to_numpy()).all():
        raise ValueError("Training features contain missing, invalid, or non-finite values")
    if "cpu_percent" in values and not values["cpu_percent"].between(0, 100).all():
        raise ValueError("cpu_percent training values must be between 0 and 100")
    if values.empty:
        raise ValueError("Training data is empty")
    if "timestamp" in training:
        timestamps = pd.to_datetime(training["timestamp"], errors="coerce")
        if timestamps.isna().any() or timestamps.duplicated().any() or not timestamps.is_monotonic_increasing:
            raise ValueError("Training timestamps must be valid, unique, and chronological")

    estimator = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
            (
                "isolation_forest",
                IsolationForest(
                    n_estimators=300,
                    contamination=contamination,
                    random_state=RANDOM_STATE,
                ),
            ),
        ]
    )
    estimator.fit(values)
    metadata: dict[str, object] = {
        "model_name": "IsolationForest",
        "model_status": "trained",
        "feature_names": FEATURES,
        "dataset": "Numenta Anomaly Benchmark v1.1 realAWSCloudwatch/ec2_cpu_utilization_5f5533.csv",
        "training_data_path": str(training_path),
        "training_data_sha256": _sha256(training_path),
        "training_rows": int(len(values)),
        "training_date_utc": datetime.now(timezone.utc).isoformat(),
        "training_policy": "chronological first 70%; anomaly-window observations excluded; evaluation labels never passed to fit",
        "contamination_assumption": contamination,
        "random_state": RANDOM_STATE,
        "n_estimators": 300,
        "preprocessing": ["median imputation", "standard scaling"],
        "scikit_learn_version": sklearn.__version__,
        "license": "MIT License; see data/raw/nab/LICENSE.txt",
        "limitations": [
            "Univariate CPU-only model; it does not learn memory, latency, HTTP errors, request rate, or restart behavior.",
            "Anomaly score is an uncalibrated Isolation Forest score, not a probability.",
        ],
    }

    model_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    if not force and (model_path.exists() or metadata_path.exists()):
        raise FileExistsError("Model outputs appeared during training; refusing to overwrite them")
    with tempfile.NamedTemporaryFile(dir=model_path.parent, suffix=".joblib.tmp", delete=False) as temporary:
        temporary_model_path: Path | None = Path(temporary.name)
    try:
        joblib.dump(estimator, temporary_model_path)
        if not force:
            os.link(temporary_model_path, model_path)
        else:
            os.replace(temporary_model_path, model_path)
        temporary_model_path = None
        metadata_path.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    finally:
        if temporary_model_path is not None and temporary_model_path.exists():
            temporary_model_path.unlink()
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--training-csv", type=Path, default=PROCESSED_ROOT / "nab" / "cpu_train.csv")
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    parser.add_argument("--metadata", type=Path, default=MODEL_METADATA_PATH)
    parser.add_argument("--contamination", type=float, default=DEFAULT_CONTAMINATION)
    parser.add_argument("--force", action="store_true", help="Replace existing model outputs after manual backup.")
    args = parser.parse_args()
    print(json.dumps(train_model(args.training_csv, args.model, args.metadata, args.contamination, args.force), indent=2))


if __name__ == "__main__":
    main()
