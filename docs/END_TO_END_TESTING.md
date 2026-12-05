# End-to-End Testing

## Automated software checks

```powershell
python -m pytest -q backend/tests
python -m compileall -q backend
npm.cmd --prefix frontend run build
git diff --check
```

These checks cover API behavior using test clients and temporary databases, authentication/role decisions, fixed-query parsing, schema migration, telemetry ingestion, deduplication, feedback, correlation, drift, and recovery restrictions. They do not simulate a live Prometheus server or replace Compose health checks.

## Docker verification checklist

On a Docker-capable workstation:

1. Run `docker compose config` and `docker compose up --build -d`.
2. Run `docker compose ps`; verify healthy status for database, Order API, Sentinel API, frontend, Prometheus, and system exporter.
3. Query `http://localhost:9090/api/v1/targets`; verify the control API, Order API, and system exporter targets are up.
4. Confirm the Order API request counter and histogram appear in Prometheus after issuing requests. Confirm system exporter values are explicitly container-scoped.
5. Use a configured OIDC operator token to collect Prometheus observations, then read persisted observations/predictions with a viewer token and confirm dashboard polling displays the same data.
6. Restart Sentinel, Prometheus, and PostgreSQL independently; verify health and persistence after each restart.
7. In a disposable local recovery profile, run bounded CPU, memory, API failure, latency, and database-dependency simulations; record telemetry, incident IDs, and timestamps. The database-dependency scenario is not a PostgreSQL service failure.
8. Verify the allowlisted recovery path only with an operator identity and explicit action. Record pre/post checks; verify unavailable health prevents a claimed success.

## Current evidence and limitations

Where Docker is unavailable, none of the live steps above have run and no live metrics, scrape status, dashboard refresh, service-restart behavior, failure detection delay, or recovery success should be reported. The available scenario endpoints do not currently cover all requested cases (for example sustained high CPU, disk-capacity mutation, actual network interruption, and restarting PostgreSQL); do not fabricate those outcomes. Synthetic test scenarios are isolated demonstrations, not ML generalization evidence.

