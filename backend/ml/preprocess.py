"""Create cleaned, label-preserving copies of NAB streams; never alter raw files."""

import argparse
from pathlib import Path

import pandas as pd

from .dataset_utils import anomaly_windows, apply_labels
from .paths import DATA_ROOT, NAB_DATASETS


def preprocess(data_root: Path = DATA_ROOT) -> dict[str, int]:
    raw_root = data_root / "raw" / "nab"
    output_root = data_root / "processed" / "nab"
    labels_path = raw_root / "labels" / "combined_windows.json"
    output_root.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}

    for dataset in NAB_DATASETS:
        relative_path = str(dataset["relative_path"])
        raw_path = raw_root / relative_path
        frame = pd.read_csv(raw_path)
        if list(frame.columns) != ["timestamp", "value"]:
            raise ValueError(f"Unexpected columns in {raw_path}: {list(frame.columns)}")

        frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
        frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
        frame = frame.dropna(subset=["timestamp", "value"]).copy()
        frame = frame.sort_values("timestamp", kind="stable").reset_index(drop=True)
        if frame["timestamp"].duplicated().any() and dataset["use"] != "inspection_only":
            raise ValueError(f"Duplicate timestamps found in {raw_path}; refusing ambiguous preprocessing")

        windows = anomaly_windows(labels_path, relative_path)
        frame["is_anomaly"] = apply_labels(frame["timestamp"], windows).astype("int8")
        safe_name = str(dataset["id"])
        if dataset["id"] == "nab_aws_ec2_cpu_5f5533":
            split_index = int(len(frame) * 0.7)
            training = frame.iloc[:split_index]
            evaluation = frame.iloc[split_index:]
            training = training.loc[training["is_anomaly"] == 0]
            if training.empty or evaluation.empty:
                raise ValueError("Chronological CPU train/evaluation split is empty")
            training[["timestamp", "value"]].rename(columns={"value": "cpu_percent"}).to_csv(
                output_root / "cpu_train.csv", index=False
            )
            evaluation[["timestamp", "value", "is_anomaly"]].rename(
                columns={"value": "cpu_percent"}
            ).to_csv(output_root / "cpu_evaluation.csv", index=False)
            counts["cpu_train_rows"] = int(len(training))
            counts["cpu_evaluation_rows"] = int(len(evaluation))
            counts["cpu_evaluation_anomalies"] = int(evaluation["is_anomaly"].sum())
        else:
            frame.to_csv(output_root / f"{safe_name}.csv", index=False)
            counts[f"{safe_name}_rows"] = int(len(frame))
        counts[f"{safe_name}_raw_rows"] = int(len(pd.read_csv(raw_path)))
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DATA_ROOT)
    args = parser.parse_args()
    print(preprocess(args.data_dir))


if __name__ == "__main__":
    main()
