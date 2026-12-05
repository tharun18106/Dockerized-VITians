# Sentinel AI Detection and Evaluation

Sentinel currently uses two separate runtime detection paths, plus an offline challenger:

1. A reproducible, pretrained CPU-only model learned from the public NAB AWS EC2 CPU series.
2. The existing live seven-metric detector, which warms up from observed normal samples and uses explicit safety thresholds until trained.
3. An offline feature/model comparison challenger using causal CPU time-series features, LOF, Random Forest, and robust rolling median/MAD. It remains out of production because validation has no anomaly positives and the selected policy has poor final-segment recall.

The public model is an advisory signal, not a calibrated probability or root-cause classifier. It is not evidence that the benchmark distribution matches this application's services.

## Public Dataset Pipeline

Run these commands from the repository root:

```powershell
python -m backend.ml.download_datasets
python -m backend.ml.inspect_data
python -m backend.ml.preprocess
python -m backend.ml.train
python -m backend.ml.evaluate
```

The downloader is pinned to NAB commit `ea702d75cc2258d9d7dd35ca8e5e2539d71f3140`, verifies HTTPS host, stores SHA-256 and file sizes in [dataset_metadata.json](../data/dataset_metadata.json), and refuses to replace different raw files. Original downloads and the source MIT license stay under `data/raw/nab/`. Processed data is written separately under `data/processed/nab/`.

The model uses only `cpu_percent`, mapped directly from NAB's `value` in `ec2_cpu_utilization_5f5533.csv`. The chronological first 70% is used for training; observations covered by NAB anomaly windows are excluded. The remaining 30% is held out. Labels are not passed to training. Other selected NAB network/request streams stay separate because their units do not match Sentinel's runtime fields; the network series has duplicate timestamps, which the inspection report records and preprocessing retains only for inspection.

SMD and AIOps 2018 were assessed but not downloaded. SMD has 38 anonymous dimensions without a reliable mapping to Sentinel's named metrics. The AIOps source is KPI-oriented and the repository's MIT license does not establish separate dataset/competition terms. The supplied `normal_training.csv`, `evaluation_labeled.csv`, and `sample_application_logs.csv` were not found.

See [FEATURE_MAPPING.md](FEATURE_MAPPING.md) for per-field mapping and [dataset_summary.json](../backend/reports/dataset_summary.json) for actual quality counts and source assessments.

## Training Details

- Algorithm: `StandardScaler` + `IsolationForest`, 300 estimators, `random_state=17`.
- Training source: normal-only observations from one NAB AWS CPU time series.
- Contamination: `0.02`, an explicit assumed training contamination/decision threshold; not estimated from evaluation labels.
- Metadata records the training CSV digest, row count, feature order, timestamp, library version, and source.
- Model artifacts: `backend/models/nab_cpu_isolation_forest.joblib` and its JSON metadata.
- Training refuses to overwrite an existing model unless explicitly called with `--force`.

The benchmark evaluation is intentionally candid: the held-out CPU series has substantial distribution shift from the early training range. The current model therefore has high false positives and should not be treated as production-ready. See `backend/reports/` for the original baseline evaluation and `results/` for baseline reproduction, challenger comparison, threshold analysis, and measured values. Supervised models use labels only in the first chronological training window. All challengers are marked advisory; the final period was already used to report the original baseline and is not a fresh untouched test.

The live public model uses only its recorded feature order and preprocessing pipeline. If the artifact is missing or CPU is absent, inference reports model unavailability/missing features and uses explicitly identified safety-threshold fallback. Metrics are validated for type, finiteness, and range; prediction source is recorded as `live` or `simulated`.

## API

- `GET /api/ml/status` — load state and fallback availability.
- `POST /api/ml/predict` — validate, score, persist a prediction, and create plus deterministically investigate an incident when anomalous.
- `GET /api/ml/evaluation` — generated public-data evaluation report or `not_evaluated`.
- `GET /api/ml/model-info` — model features, source, training settings, and artifact status.

Request body accepts either `{"metrics": {"cpu_percent": 42.0}, "data_source": "live"}` or direct metric keys with optional `data_source` and timezone-aware `observed_at`. Unknown, nonnumeric, nonfinite, and out-of-range values return `422`. A missing CPU feature uses the documented threshold fallback rather than inserting a fabricated CPU value. Model-only anomalies remain advisory unless deployment metadata and independent quality gates pass.

## Investigation and Safety

Isolation Forest detects observations that differ from its training distribution; it cannot independently identify the root cause. Detected incidents store metric evidence, a deterministic investigation, supporting observations, and prediction provenance. The existing optional Gemini investigation can explain stored evidence, but its output is validated and it cannot execute commands. Recovery remains a separate, human-approved, allowlisted action.
