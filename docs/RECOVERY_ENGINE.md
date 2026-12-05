# Recovery Engine

## Current safety model

Sentinel separates recommendation from execution. Recommendations and evidence-based investigations do not invoke recovery. Execution is disabled by default and is permitted only in the explicitly enabled local test mode with an authenticated operator approval.

The only execution operation is a fixed restart of the configured Order API test container. It does not accept a caller-selected container or shell command. The implementation checks the configured container name and Compose service label, records approval and pre-action health, applies a bounded Docker SDK restart, then checks post-action application/container health and records the result. Duplicate decisions are rejected, and a failed verification is not returned as success.

## Isolation and blockers

The optional `recovery-test` Compose profile exposes a Docker socket proxy. That boundary grants privileged host-control capability even though the Sentinel endpoint's action is fixed and allowlisted. Use only a disposable local environment, keep recovery disabled otherwise, and never deploy this Docker-socket operation in production.

Docker is unavailable in the current Windows environment: WSL is not installed, Docker Desktop was not found at its standard executable paths, and the Docker CLI/engine are unavailable. Recovery execution, live service health checks, and post-restart recovery are therefore **BLOCKED / NOT VERIFIED**. No container was started or restarted. Automated tests cover authorization, disabled-by-default behavior, allowlisting, mocked restart flow, duplicate prevention, and mocked verification failure; they are not proof of a real recovery.

Do not enable the `recovery-test` Compose profile until Docker is installed and responding and the operator has confirmed this is a disposable local environment. The profile uses a Docker socket proxy restricted by configuration; it is still privileged host control and is not appropriate for production. The default Compose profile does not start that proxy.

## Future production requirements

Do not add arbitrary AI-generated commands. Any future production executor needs a provider-native narrowly scoped operation, separate authorization and approval, idempotency, rate limits/cooldown, timeout enforcement, immutable audit retention, pre/post health checks, and tested escalation/rollback. No such production executor exists.

See [RECOVERY_EXECUTION.md](RECOVERY_EXECUTION.md), [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md), and [DOCKER_DEPLOYMENT.md](DOCKER_DEPLOYMENT.md).
