"""Inspect source and processed CSVs and record data-quality summaries."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .dataset_utils import anomaly_windows, apply_labels, inspect_frame
from .paths import DATA_ROOT, NAB_DATASETS, RAW_ROOT, REPORTS_ROOT

STARTER_FILES = (
    "normal_training.csv",
    "evaluation_labeled.csv",
    "sample_application_logs.csv",
)


def inspect_datasets(data_root: Path = DATA_ROOT) -> dict[str, object]:
    raw_nab = data_root / "raw" / "nab"
    labels_path = raw_nab / "labels" / "combined_windows.json"
    datasets: list[dict[str, object]] = []
    for item in NAB_DATASETS:
        relative_path = str(item["relative_path"])
        source_path = raw_nab / relative_path
        frame = pd.read_csv(source_path)
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
        frame["is_anomaly"] = apply_labels(
            frame["timestamp"],
            anomaly_windows(labels_path, relative_path),
        ).astype("int8")
        record = inspect_frame(frame)
        record.update(
            {
                "id": item["id"],
                "path": str(source_path.relative_to(data_root)),
                "use": item["use"],
                "mapping": item["mapping"],
                "file_size_bytes": source_path.stat().st_size,
            }
        )
        datasets.append(record)

    starter_files = {}
    for name in STARTER_FILES:
        candidates = [
            data_root / name,
            data_root / "raw" / name,
            RAW_ROOT.parent / name,
        ]
        found = next((path for path in candidates if path.is_file()), None)
        starter_files[name] = (
            {"status": "found", "path": str(found)}
            if found
            else {"status": "absent"}
        )

    summary: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_type": "public_real_dataset",
        "source": "Numenta Anomaly Benchmark (NAB), pinned repository commit",
        "datasets": datasets,
        "starter_files": starter_files,
        "other_sources_assessed": [
            {
                "dataset": "Server Machine Dataset (SMD)",
                "source_url": "https://github.com/NetManAIOps/OmniAnomaly/tree/master/ServerMachineDataset",
                "license": "MIT in ServerMachineDataset/LICENSE",
                "download_status": "not_downloaded",
                "assessment": "Relevant labeled multivariate server telemetry, but its 38 dimensions are anonymous and no reliable mapping to Sentinel CPU/memory/latency fields is supplied.",
            },
            {
                "dataset": "AIOps 2018 KPI-Anomaly-Detection",
                "source_url": "https://github.com/NetManAIOps/KPI-Anomaly-Detection/tree/master/Finals_dataset",
                "license": "Repository LICENSE is MIT; separate dataset/competition terms were not verified.",
                "download_status": "not_downloaded",
                "assessment": "KPI-oriented data does not provide verified CPU/memory feature semantics; public archives are about 16 MB each and were not needed for the mapped CPU benchmark.",
            },
        ],
        "compatibility_note": (
            "Each NAB CSV is an independent single-metric series. They are never joined into "
            "one multivariate frame because their timestamps and units do not establish aligned observations."
        ),
    }
    output = REPORTS_ROOT / "dataset_summary.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    print(json.dumps(inspect_datasets(), indent=2))


if __name__ == "__main__":
    main()
