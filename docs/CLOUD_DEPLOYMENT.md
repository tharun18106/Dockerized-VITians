# Cloud Deployment Readiness

Cloud deployment has **not** been performed or verified. Protected routes now validate OIDC tokens and roles, but no provider configuration has been tested. The local Compose recovery path depends on a Docker socket proxy, which is not appropriate for a publicly reachable cloud service.

## Recommended Demonstration Boundary

- Deploy the frontend and read-only observability API to a private, authenticated environment (for example AWS App Runner/ECS or an equivalent managed container service).
- Use a managed PostgreSQL service and a secret manager for database and optional LLM credentials.
- Disable `SENTINEL_LOCAL_TEST_MODE` and do not deploy the Compose Docker socket proxy.
- Keep failure injection and restart demonstrations local until recovery is reimplemented as an explicit provider-native action with narrowly scoped IAM permissions, resource allowlists, operator authentication, approval records, timeouts, and verification.
- Restrict ingress, enable TLS, configure backups/retention, and add cost/budget alerts before opening access.

## Remaining Requirements

1. Select the cloud provider, region, account/subscription, and demo domain.
2. Supply authorized deployment credentials through the provider's secure login workflow (never paste secrets into chat or commit them).
3. Choose the exact component to deploy and its monthly budget; the current local Docker-control functionality must remain disabled.
4. Generate and review provider-native infrastructure, deploy, then verify the public health endpoint and resource inventory.

No dollar estimate is included because provider, region, instance sizing, traffic, retention, and availability requirements have not been selected. Estimate the managed container runtime, PostgreSQL, logs/metrics retention, storage, and network egress before provisioning; use a budget alert and teardown plan for the hackathon environment.

No resource IDs, cloud costs, availability claims, or deployment completion are reported until those steps have actually been performed and verified.