# Recovery Execution

## Default posture

Autonomous recovery is disabled. Recommendation endpoints return an allowlisted action plan but do not execute it. Execution is possible only when `SENTINEL_LOCAL_TEST_MODE=true` in the isolated local Compose profile and the caller has an operator role.

## Current test-only operation

The only execution path is a fixed restart of the configured Order API test container. It does not accept a shell command or caller-selected container. The service must match the configured name and carry the expected Compose service label. Before restart, Sentinel persists the decision and records a health check. It then invokes the Docker SDK with a bounded timeout, collects post-restart container/application health and observed telemetry, and audits the result. A verification failure is not reported as success. A pre-action exception blocks the restart.

Duplicate decisions are rejected. Approval and rejection identities come from the verified OIDC subject, not a request-body label. Recovery state and audit events are attached to the incident.

## Isolation and verification

The `recovery-test` Compose profile exposes a Docker socket proxy to the Sentinel API; this is privileged host control even when application code restricts the intended operation. Use only a disposable local environment, inspect the target container before approval, and keep published ports on loopback. Recovery execution has not been verified if Docker is unavailable.

## Production blockers

Do not expose Docker socket access in a production deployment. A future executor must use a provider-native, narrowly scoped operation with separate authorization, approval, idempotency, rate limits, pre/post health checks, audit retention, rollback/escalation, and a tested execution timeout. No production recovery operation is implemented.

