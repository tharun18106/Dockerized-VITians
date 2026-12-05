# Prometheus Integration

## Components and metric types

`infrastructure/prometheus/prometheus.yml` is the Compose config for the Sentinel control API, Order API, and system-exporter container. `infrastructure/prometheus/prometheus.windows.yml` uses loopback targets for native Windows development; both scrape every 10 seconds.

- Order API request totals are Prometheus counters labeled by service, host, method, route, and status code.
- Request duration is a histogram in seconds. Sentinel calculates a two-minute mean latency in milliseconds from the histogram's `_sum` and `_count` rates; it does not claim that this is a latency percentile.
- Order API active requests are a gauge.
- System CPU, memory, and disk utilization are gauges in percent.
- System disk and network byte totals are counters. Sentinel converts them to per-second rates using PromQL `rate()`; Prometheus handles counter resets in the rate calculation.
- HTTP 5xx rate is calculated as a percentage of observed requests; availability is Prometheus's `up` gauge for the Order API scrape target.

In Compose, the system exporter observes resources visible inside its container. It does not mount host `/proc`, `/sys`, or the Docker socket, and those values must not be presented as physical-host utilization. In native Windows mode, the same exporter runs as a host process and reads host resources via `psutil`.

## Collection and mapping

The optional Sentinel background poller queries only expressions in `backend/telemetry_adapters.py`; callers cannot submit arbitrary PromQL. The query adapter requires service and host labels and pairs each fixed query with `timestamp(expression)` to record the source vector sample timestamp rather than the instant-query evaluation time. A result with no matching source timestamp is skipped. The exposition-text adapter preserves explicit sample timestamps. Scope is part of the idempotency identity so host and container measurements remain distinct. Explicit mappings prevent unrelated metric families from being silently combined.

Prometheus collection is configured with `PROMETHEUS_URL`, `SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS`, and `SENTINEL_PROMETHEUS_COLLECTION_INTERVAL_SECONDS`. The Compose stack sets the internal URL to `http://prometheus:9090`.

## Native Windows setup

This mode uses the existing FastAPI `/metrics` endpoints and `backend/system_exporter.py`; it does not require Docker, WSL, a third-party exporter, or a change to the Compose config. Sentinel and Order API expose Prometheus text-format metrics at `http://127.0.0.1:8000/metrics` and `http://127.0.0.1:8001/metrics`. The Order API's `/api/metrics` is JSON and is not a Prometheus scrape endpoint. The system exporter on port 9101 uses `psutil` on the Windows host for real CPU, memory, disk, disk-I/O, and network observations.

The separate [`prometheus.windows.yml`](../infrastructure/prometheus/prometheus.windows.yml) targets those three loopback endpoints. The existing `prometheus.yml` remains Docker-service-name based for Compose. This avoids breaking either runtime. Targets are:

| Job | Target | Data |
|---|---|---|
| `sentinel-control-api` | `127.0.0.1:8000/metrics` | Sentinel process and currently observed gauges |
| `order-api` | `127.0.0.1:8001/metrics` | Real Order API request counter and duration histogram |
| `sentinel-system-exporter` | `127.0.0.1:9101/metrics` | Current Windows host CPU, memory, disk and cumulative I/O/network counters |

Install the official Prometheus `v3.16.0` Windows AMD64 archive as a user-level portable app. These commands download the release and checksum list from the official Prometheus GitHub release, verify SHA-256 before extraction, and keep the database outside the repository:

```powershell
$version = "3.16.0"
$release = "https://github.com/prometheus/prometheus/releases/download/v$version"
$work = Join-Path $env:TEMP "prometheus-$version-$([guid]::NewGuid().ToString('N'))"
$zip = Join-Path $work "prometheus-$version.windows-amd64.zip"
$checksums = Join-Path $work "sha256sums.txt"
$extract = Join-Path $work "extract"
$install = Join-Path $env:LOCALAPPDATA "Programs\Prometheus"
$data = Join-Path $env:LOCALAPPDATA "Prometheus\data"

if (Test-Path $install) { throw "Install already exists; do not overwrite it: $install" }
if (Test-Path $data) { throw "Data directory already exists; preserve it: $data" }
New-Item -ItemType Directory -Path $work | Out-Null
curl.exe -fLsS "$release/prometheus-$version.windows-amd64.zip" -o $zip
curl.exe -fLsS "$release/sha256sums.txt" -o $checksums
$checksumLine = Select-String -Path $checksums -Pattern "\s+prometheus-$version\.windows-amd64\.zip$" | Select-Object -First 1
if (-not $checksumLine) { throw "Official SHA-256 entry was not found." }
$expected = ($checksumLine.Line -split "\s+")[0].ToLowerInvariant()
$actual = (Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected) { throw "Prometheus archive SHA-256 mismatch; do not extract or run it." }

Expand-Archive -LiteralPath $zip -DestinationPath $extract
$releaseDir = Join-Path $extract "prometheus-$version.windows-amd64"
New-Item -ItemType Directory -Force -Path (Split-Path $install) | Out-Null
Move-Item -LiteralPath $releaseDir -Destination $install
New-Item -ItemType Directory -Force -Path $data | Out-Null
Remove-Item -LiteralPath $work -Recurse -Force
```

In a PowerShell terminal at the repository root, start the existing Windows host exporter:

```powershell
$env:SENTINEL_HOST_ID = "local-windows-dev"
python -m uvicorn system_exporter:app --app-dir backend --host 127.0.0.1 --port 9101
```

In another terminal, start Prometheus bound only to loopback:

```powershell
$config = Join-Path (Get-Location) "infrastructure\prometheus\prometheus.windows.yml"
$prometheus = Join-Path $env:LOCALAPPDATA "Programs\Prometheus\prometheus.exe"
$data = Join-Path $env:LOCALAPPDATA "Prometheus\data"
& (Join-Path $env:LOCALAPPDATA "Programs\Prometheus\promtool.exe") check config $config
& $prometheus "--config.file=$config" "--storage.tsdb.path=$data" "--web.listen-address=127.0.0.1:9090"
```

Start Sentinel only after Prometheus is ready. Set these variables in the Sentinel API terminal before launching the README's existing Uvicorn command:

```powershell
$env:PROMETHEUS_URL = "http://127.0.0.1:9090"
$env:SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS = "30"
$env:SENTINEL_PROMETHEUS_COLLECTION_INTERVAL_SECONDS = "30"
```

The collector queries only its existing fixed PromQL list in the background. It does not change viewer/operator authentication, issue tokens, or enable recovery. `POST /api/telemetry/prometheus/collect` remains operator-protected. To stop the processes, use Ctrl+C in their terminals; Prometheus keeps its TSDB under the user profile between runs.

Verify readiness, targets, actual sampled values, and source-sample freshness after several scrape intervals:

```powershell
Invoke-WebRequest http://127.0.0.1:9090/-/ready
Invoke-RestMethod http://127.0.0.1:9090/api/v1/targets
Invoke-RestMethod 'http://127.0.0.1:9090/api/v1/query?query=up'
Invoke-RestMethod 'http://127.0.0.1:9090/api/v1/query?query=sentinel_host_cpu_utilization_percent'
Invoke-RestMethod 'http://127.0.0.1:9090/api/v1/query?query=sentinel_host_memory_utilization_percent'
Invoke-RestMethod 'http://127.0.0.1:9090/api/v1/query?query=sum%20by%20(service_id%2Chost_id)%20(rate(sentinel_http_requests_total%5B2m%5D))'
Invoke-RestMethod 'http://127.0.0.1:9090/api/v1/query?query=1000%20*%20sum%20by%20(service_id%2Chost_id)%20(rate(sentinel_http_request_duration_seconds_sum%5B2m%5D))%20%2F%20sum%20by%20(service_id%2Chost_id)%20(rate(sentinel_http_request_duration_seconds_count%5B2m%5D))'
Invoke-RestMethod 'http://127.0.0.1:9090/api/v1/query?query=timestamp(sentinel_host_cpu_utilization_percent)'
```

Requests to `/api/orders` are necessary before request-rate and latency rates exist; do not generate simulated errors to populate a metric. A 5xx rate is unavailable until actual 5xx requests have been observed and scraped. An empty query result means unavailable, not zero. Query `timestamp(metric)` to check the stored sample timestamp; compare it to current UTC time and investigate stale data rather than treating an old sample as live.

## Verification

Local adapter tests validate fixed queries, normalized labels/units, timestamp handling, and deduplication:

```powershell
python -m pytest -q backend/tests/test_prometheus_integration.py backend/tests/test_shadow_telemetry.py
```

Those tests do not establish that a Prometheus server started or scraped a live target. With Docker available:

```powershell
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:9090/api/v1/targets
Invoke-RestMethod http://localhost:8000/health
```

Confirm every expected target is `up`, then use an authenticated operator token to call `POST /api/telemetry/prometheus/collect`. Confirm the response accepted observations and that an authenticated viewer can read `/api/telemetry/shadow`. Do not count synthetic scenarios as real infrastructure results.

### Current environment result (2026-12-05)

**PASS — Native Windows Prometheus:** Installed the official Prometheus `v3.16.0` Windows AMD64 release under the current user's local programs directory. The downloaded archive matched the official SHA-256 `89c03c2f24400fb58668440b6d7226f68564acda27d657e77acfbda42be32cb3`; `promtool check config infrastructure/prometheus/prometheus.windows.yml` passed. Prometheus readiness returned HTTP 200 on `127.0.0.1:9090`.

**PASS — Scraping and persisted telemetry:** At the 2026-12-05 22:20:56–22:21:00 +05:30 snapshot, all three native targets (`sentinel-control-api`, `order-api`, `sentinel-system-exporter`) were `up`; Prometheus's `up` vector returned `1` for each. The two API `/metrics` endpoints returned Prometheus text format, and the system exporter returned HTTP 200 with `scope=host`. Actual host sample queries returned CPU `52%` and memory `96.7%`; source sample timestamps were about 2 seconds old. Real `/api/orders` requests produced a two-minute request rate of `0.1091 requests/s` and mean latency of `1.785 ms`. These are point-in-time local observations, not performance guarantees.

Sentinel was restarted with its existing fixed-query poller enabled at 30-second intervals. Its startup log reported `accepted=10 duplicates=0`; SQLite schema version 5 contains current Prometheus observations for CPU, memory, disk, disk/network rates, request rate, mean latency, and service availability, each marked `on_time`. The observed Order API availability was `1.0`.

**Unavailable, not zero:** No real HTTP 5xx response was observed, so the 5xx-rate PromQL query returned an empty vector and Sentinel stored no 5xx-rate observation. No failures were simulated to manufacture data. OIDC is still unconfigured; protected metrics/adaptive endpoints returned HTTP 401 without a token, so authenticated dashboard metrics remain unavailable.

**BLOCKED — Docker Compose:** Docker CLI/engine and WSL are unavailable in this environment. The Compose deployment and its container-scoped telemetry were not run or verified. The Docker config still targets `sentinel-api:8000`, `order-api:8001`, and `system-exporter:9101`; do not treat that config as evidence of Compose health.

Backend regression suite: `python -m pytest -q backend/tests` — **75 passed**, 15 dependency deprecation warnings. Python compilation and `git diff --check` passed.

After Docker is installed and `docker version` shows both client and server, Compose can be verified separately:

```powershell
docker compose config
docker compose up -d
docker compose ps
Invoke-RestMethod http://localhost:9090/api/v1/targets
Invoke-RestMethod 'http://localhost:9090/api/v1/query?query=up'
Invoke-RestMethod http://localhost:8000/health
Invoke-WebRequest http://localhost:5173
```

For the native setup, live scraping and persistence were verified above using the existing background poller. In either mode, protected shadow/dashboard routes still require a real authenticated viewer token. Do not generate or bypass authentication to inspect them.

## Limitations

Prometheus target availability is scrape-target availability, not an end-user service SLO. The latency value is a mean over a rolling rate window, not a percentile. The native Windows host exporter is now verified; Compose/container-scoped telemetry is still unverified in this environment. OIDC-backed dashboard access remains blocked until a trusted provider and viewer token are configured.
