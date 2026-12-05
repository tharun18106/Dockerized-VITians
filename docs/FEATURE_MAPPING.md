# Public Dataset Feature Mapping

The NAB source files are independent time series. They are never joined into a multivariate table; matching timestamps alone would not prove they describe the same host or service.

| Sentinel feature | Public source field | Units / interpretation | Use |
| --- | --- | --- | --- |
| `cpu_percent` | NAB `ec2_cpu_utilization_5f5533.csv:value` | CPU utilization percent | Direct mapping; only public feature used for the pretrained model |
| `memory_percent` | None in selected NAB files | Percent of memory limit | No public training feature; live value remains available to the separate detector |
| `api_latency_ms` | None | Milliseconds from active probe/service telemetry | No public training feature |
| `http_5xx_rate_percent` / `error_rate` | None | Percent of requests returning server errors | No public training feature |
| `requests_per_second` / `request_rate` | NAB `elb_request_count_8c0756.csv:value` | Request count per observation interval, not a per-second rate | Inspected separately; not converted or used for training |
| Network traffic | NAB `ec2_network_in_5abac7.csv:value` | Bytes received per observation interval | Inspected separately; not equivalent to request rate or active connections |
| `active_connections` | None | Concurrent connections | No public training feature |
| `container_restart_count` / `restart_count` | None | Restart count | No public training feature |

NAB's selected CPU stream has 4,032 observations; network ingress has 4,730 observations and 11 repeated timestamps; ELB request count has 4,032 observations. NAB annotation windows are retained as point labels on processed copies. The raw CSVs and labels remain unchanged.

## Other Assessed Sources

- [Server Machine Dataset](https://github.com/NetManAIOps/OmniAnomaly/tree/master/ServerMachineDataset): source folder contains a MIT license and labeled multivariate server time series. The 38 dimensions are anonymous, so a defensible named-feature mapping to Sentinel's live measurements was not established.
- [AIOps 2018 KPI dataset](https://github.com/NetManAIOps/KPI-Anomaly-Detection/tree/master/Finals_dataset): KPI values are not identified as CPU/memory in a way that supports the Sentinel schema; dataset-specific competition terms were not verified. Not downloaded.
- `normal_training.csv`, `evaluation_labeled.csv`, and `sample_application_logs.csv`: absent from the workspace at inspection time.

See `data/dataset_metadata.json` for pinned source URLs, sizes, SHA-256 digests, license attribution, and download timestamp. See `backend/reports/dataset_summary.json` for missing/duplicate/type/timestamp/label analysis.
