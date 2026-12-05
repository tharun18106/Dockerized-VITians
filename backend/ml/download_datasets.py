"""Download pinned public dataset files without replacing existing raw data."""

import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

from .paths import NAB_DATASETS, NAB_LABELS_URL, NAB_LICENSE_URL, NAB_RAW_BASE


def _download(url: str) -> bytes:
    if not url.startswith("https://raw.githubusercontent.com/"):
        raise ValueError(f"Untrusted dataset host in URL: {url}")
    request = Request(url, headers={"User-Agent": "SentinelAI-dataset-pipeline/1.0"})
    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(f"Download failed with HTTP {response.status}: {url}")
        return response.read()


def _save_immutable(path: Path, content: bytes) -> dict[str, object]:
    digest = hashlib.sha256(content).hexdigest()
    if path.exists():
        existing_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if existing_digest == digest:
            return {"sha256": digest, "size_bytes": len(content), "already_present": True}
        raise FileExistsError(f"Refusing to overwrite existing file with different content: {path}")

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as temporary:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            os.link(temporary_name, path)
        except FileExistsError:
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise
        return {"sha256": digest, "size_bytes": len(content), "already_present": False}
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def download(data_root: Path) -> dict[str, object]:
    raw_root = data_root / "raw" / "nab"
    records: list[dict[str, object]] = []
    for dataset in NAB_DATASETS:
        relative_path = str(dataset["relative_path"])
        url = f"{NAB_RAW_BASE}/{relative_path}"
        record = _save_immutable(raw_root / relative_path, _download(url))
        record.pop("already_present")
        records.append(
            {
                **dataset,
                "original_url": url,
                **record,
            }
        )

    labels_record = _save_immutable(
        raw_root / "labels" / "combined_windows.json",
        _download(NAB_LABELS_URL),
    )
    license_record = _save_immutable(raw_root / "LICENSE.txt", _download(NAB_LICENSE_URL))
    labels_record.pop("already_present")
    license_record.pop("already_present")
    metadata_path = data_root / "dataset_metadata.json"
    previous_metadata = {}
    if metadata_path.is_file():
        previous_metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata = {
        "dataset": "Numenta Anomaly Benchmark (NAB) v1.1",
        "repository": "https://github.com/numenta/NAB",
        "repository_commit": NAB_RAW_BASE.rsplit("/", 1)[-1],
        "license": "MIT License (repository LICENSE.txt; retain attribution)",
        "license_url": NAB_LICENSE_URL,
        "downloaded_at_utc": previous_metadata.get(
            "downloaded_at_utc", datetime.now(timezone.utc).isoformat()
        ),
        "datasets": records,
        "labels": {
            "original_url": NAB_LABELS_URL,
            **labels_record,
            "meaning": "Combined labeled anomaly windows; timestamps in each inclusive interval are anomalous.",
        },
        "license_file": {"path": "raw/nab/LICENSE.txt", **license_record},
        "limitations": [
            "The selected CloudWatch files are separate univariate series, not aligned multivariate records.",
            "Only the CPU utilization file is used to train and evaluate the runtime CPU model.",
            "NAB anomaly windows are benchmark labels, not ground-truth IT incident root causes.",
            "The model has no direct training evidence for memory, latency, HTTP errors, or container restarts.",
        ],
    }
    metadata_bytes = (json.dumps(metadata, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _save_immutable(metadata_path, metadata_bytes)
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args()
    result = download(args.data_dir)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
