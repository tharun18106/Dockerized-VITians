# Docker Compose Deployment

## Install and verify Docker Desktop on Windows

### Environment check (2026-12-05)

| Check | Result |
|---|---|
| Windows | Windows 11 Home Single Language, build 26200 |
| WSL | **Not installed**; `wsl --status` exited 50 and `wsl --version` exited 1 |
| Docker Desktop executable | Not found at the standard Program Files paths |
| Docker CLI | Not found on PATH; `docker --version` could not run |
| Docker Engine/client-server | **Unavailable**; `docker version` and `docker info` could not run |
| Compose v2 | **Unavailable**; `docker compose version` could not run |
| Deployment | **Not attempted**; engine prerequisite is unmet |

The user reported that the Docker Desktop installer was downloaded, but the installer file itself was not located or executed in this check. No Windows feature or system setting was changed.

Do not treat deployment as attempted or verified until Docker Desktop is installed and its engine is responding.

1. Review the current [Docker Desktop for Windows installation guide](https://docs.docker.com/desktop/setup/install/windows-install/) and run the downloaded official Docker Desktop installer. Choose the WSL 2 backend.
2. WSL is not installed. From an elevated PowerShell window, you can install it with `wsl --install`; this changes Windows features and may require a restart. This command was **not** run because system changes require the user's approval.
3. Start Docker Desktop and wait for its engine to report that it is running.
4. In a new PowerShell window, verify all of the following before deploying:

```powershell
wsl --status
wsl --version
docker version
docker compose version
docker info
```

`docker version` must show both client and server sections; Compose v2 must respond, and `docker info` must return engine details. If the server section is absent or a command fails, resolve Docker Desktop/WSL setup before continuing. These steps have **not** been run successfully in the current environment.

## Local setup

Requires verified Docker Desktop with Compose v2. Create a local environment file and replace the database password placeholder:

```powershell
Copy-Item .env.example .env
```

Set `POSTGRES_PASSWORD` to a strong local-only value. Configure `SENTINEL_OIDC_ISSUER`, `SENTINEL_OIDC_AUDIENCE`, and `SENTINEL_OIDC_JWKS_URL` from a trusted provider before using protected endpoints. Keep `.env` out of source control.

Validate and start:

```powershell
docker compose config
docker compose up --build -d
docker compose ps
```

The standard stack publishes the dashboard, Sentinel API, and Prometheus only on loopback. PostgreSQL, Order API, and system exporter are internal services; persistent volumes hold PostgreSQL and Prometheus data. Restart policies, health checks, bounded resource settings, and service health dependencies are configured in `docker-compose.yml`.

URLs:

- Dashboard: `http://localhost:5173`
- API health: `http://localhost:8000/health`
- API docs: `http://localhost:8000/docs`
- Prometheus: `http://localhost:9090`

## Optional isolated recovery test

Recovery is disabled by default. Only for a disposable local environment, set `SENTINEL_LOCAL_TEST_MODE=true` and `SENTINEL_ENABLE_SIMULATION=true`, then start the `recovery-test` profile:

```powershell
docker compose --profile recovery-test up --build -d
```

This adds a Docker socket proxy and allows bounded failure injection and the one fixed Order API restart path. The proxy grants privileged container-control capability and must not be exposed or used in production. Return to the default-safe configuration after testing.

## Shutdown and persistent data

```powershell
docker compose down
```

This preserves named volumes. `docker compose down -v` deletes the local database and Prometheus history; use it only when intentional data removal is approved.

## Verification status

Do not infer deployment success from configuration parsing or unit tests. Verify each container's health, Prometheus target status, Sentinel collection, authenticated dashboard data, restart behavior, and data persistence after service/database restarts. These live checks are unverified if Docker is unavailable.
