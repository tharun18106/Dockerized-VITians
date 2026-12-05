import json
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


def anomaly_windows(labels_path: Path, dataset_relative_path: str) -> list[tuple[datetime, datetime]]:
    labels: dict[str, list[list[str]]] = json.loads(labels_path.read_text(encoding="utf-8"))
    raw_windows = labels.get(dataset_relative_path)
    if raw_windows is None and dataset_relative_path.startswith("data/"):
        raw_windows = labels.get(dataset_relative_path.removeprefix("data/"))
    if raw_windows is None:
        raise KeyError(f"No anomaly labels found for {dataset_relative_path}")
    return [
        (pd.to_datetime(start).to_pydatetime(), pd.to_datetime(end).to_pydatetime())
        for start, end in raw_windows
    ]


def apply_labels(
    timestamps: pd.Series,
    windows: list[tuple[datetime, datetime]],
) -> pd.Series:
    labeled = pd.Series(False, index=timestamps.index, dtype=bool)
    for start, end in windows:
        labeled |= timestamps.between(start, end, inclusive="both")
    return labeled


def inspect_frame(frame: pd.DataFrame, timestamp_column: str = "timestamp") -> dict[str, Any]:
    timestamp = pd.to_datetime(frame[timestamp_column], errors="coerce")
    numeric = frame.drop(columns=[timestamp_column]).select_dtypes(include="number")
    result: dict[str, Any] = {
        "rows": int(len(frame)),
        "columns": list(frame.columns),
        "data_types": {name: str(dtype) for name, dtype in frame.dtypes.items()},
        "missing_values": {name: int(count) for name, count in frame.isna().sum().items()},
        "duplicate_rows": int(frame.duplicated().sum()),
        "duplicate_timestamps": int(timestamp.duplicated().sum()),
        "invalid_timestamps": int(timestamp.isna().sum()),
        "timestamps_monotonic": bool(timestamp.is_monotonic_increasing),
        "timestamp_start": timestamp.min().isoformat() if timestamp.notna().any() else None,
        "timestamp_end": timestamp.max().isoformat() if timestamp.notna().any() else None,
        "numeric_summary": {},
    }
    for column in numeric:
        values = pd.to_numeric(numeric[column], errors="coerce")
        raw_values = values.to_numpy(dtype=float, na_value=np.nan)
        finite_mask = np.isfinite(raw_values)
        finite_values = values.loc[finite_mask]
        result["numeric_summary"][column] = {
            "invalid_numeric_values": int((~finite_mask).sum()),
            "min": float(finite_values.min()) if not finite_values.empty else None,
            "max": float(finite_values.max()) if not finite_values.empty else None,
            "mean": float(finite_values.mean()) if not finite_values.empty else None,
            "std": float(finite_values.std()) if len(finite_values) > 1 else None,
            "quantiles": {
                str(int(quantile * 100)): float(finite_values.quantile(quantile))
                for quantile in (0.25, 0.5, 0.75)
            } if not finite_values.empty else {},
        }
    if "is_anomaly" in frame:
        result["anomaly_labels"] = {
            "normal": int((frame["is_anomaly"] == 0).sum()),
            "anomaly": int((frame["is_anomaly"] == 1).sum()),
        }
    return result
