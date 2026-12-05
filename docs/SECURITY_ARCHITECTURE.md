# Security Architecture

## Identity and authorization

Sentinel accepts OIDC access tokens signed with RS256 and retrieves signing keys from the configured JWKS URL. It validates signature, issuer, audience, subject, issued-at/expiration policy, and a configurable roles claim. Tokens exceeding `SENTINEL_OIDC_MAX_TOKEN_LIFETIME_SECONDS` are rejected. The JWKS client caches keys briefly and refreshes unknown key IDs. Administrator access includes operator/viewer permissions; operator includes viewer permissions.

The IdP must enforce secure authentication, password storage (if applicable), MFA, account lifecycle, and token issuance/rotation. Sentinel has no password database, login, refresh-token endpoint, or user provisioning. Configure the OIDC issuer, audience, JWKS endpoint, and role mapping before exposing protected routes. Missing identity configuration fails closed.

### Provider configuration and token requirements

The repository does not identify/configure an OIDC provider. The developer or identity administrator must supply these values from a trusted provider; do not infer them from this project:

| Setting | Required value |
|---|---|
| `SENTINEL_OIDC_ISSUER` | Exact issuer URL expected in the token's `iss` claim; compare with the provider's `issuer` in `<issuer>/.well-known/openid-configuration`. |
| `SENTINEL_OIDC_AUDIENCE` | Exact Sentinel API audience in the access token's `aud` claim. The IdP must issue a token for the API, not only for a browser client. |
| `SENTINEL_OIDC_JWKS_URL` | Trusted `jwks_uri` from the provider's discovery metadata. Production URLs must use HTTPS. |
| `SENTINEL_OIDC_ROLES_CLAIM` | Role claim name; defaults to `roles`. It must contain `viewer`, `operator`, or `administrator` as a string or list. |
| `SENTINEL_OIDC_MAX_TOKEN_LIFETIME_SECONDS` | Maximum `exp - iat`; defaults to 3600 seconds. The provider must issue a token no longer-lived than this. |

Tokens must be RS256-signed and include valid `iss`, `aud`, `sub`, `iat`, and `exp`. They must be unexpired, have `exp > iat`, and have a lifetime within the configured maximum (default one hour; validation permits 30 seconds of clock leeway). A `viewer` can read dashboard data; an `operator` inherits viewer permissions and is needed for writes/collection/recovery decisions; an `administrator` inherits both. Do not assign operator privileges only to view metrics.

The provider administrator must register/approve a development client and account, assign the API role, and provide its valid client ID, redirect URI, scopes/audience, and approved flow. The provider's official developer sign-in flow—typically authorization code with PKCE for a browser client—must return an **access token** for the Sentinel API audience. This repository has no provider-specific CLI command, OAuth client ID, token endpoint configuration, redirect route, login flow, or token issuance endpoint, so the exact acquisition command depends on the provider setup and must come from its administrator. Do not use an ID token, client secret, fabricated JWT, or token for another audience.

### Local developer token flow

This repository does **not** configure a specific identity provider and does not implement a token-acquisition flow. The checked-in `.env.example` contains blank OIDC issuer, audience, and JWKS placeholders; the local workspace's root `.env` is absent. Sentinel cannot issue a development access token.

Before using protected dashboard data, the project/identity administrator must register or configure a trusted OIDC provider and provide the issuer URL, Sentinel API audience, JWKS URL, and a development account authorized for the `viewer` role. Configure those values locally using environment variables or an ignored `.env` file. Then obtain an **access token** for that API audience through the provider's approved developer sign-in flow (typically its registered OAuth/OIDC authorization-code flow); provider-specific client IDs, redirect URIs, scopes, and token endpoint must come from that provider's registration and documentation. Do not use an ID token, client secret, fabricated JWT, or token copied from another audience. Paste the access token into the dashboard token field; the frontend sends it as `Authorization: Bearer <access-token>`. The API validates RS256 signature/JWKS, issuer, audience, expiry, subject, and the configured roles claim.

If no provider is available, protected dashboard endpoints must remain unavailable. Do not disable auth or add a development bypass to make the charts populate. Never paste access tokens into source code, issue trackers, logs, or chat.

Protected writes and actions require operator authorization; retention pruning requires administrator. Reviewer and approver labels in request bodies do not establish identity. The verified token subject is used for attribution. Health and Prometheus exposition routes are unauthenticated for internal orchestration and scraping and should remain network-restricted.

## Network and secrets

CORS accepts exact configured origins and rejects `*`. Compose publishes application ports on loopback, keeps PostgreSQL and exporters internal, and does not publish the Order API's simulation administration endpoint. Secrets belong in a protected local environment file or a deployment secret manager; never commit `.env` or log access tokens.

The dashboard holds the manually supplied OIDC access token in memory for the active page session. This is not a complete hosted login flow; production should use an established OIDC browser client and secure token lifecycle appropriate to the provider.

## Recovery boundary

Recovery is disabled unless local test mode is explicitly enabled. The action is a fixed SDK restart against a configured container name after checking its Compose service label, and the API records approval, pre-action health, outcome, and verification. The local Docker socket proxy still grants privileged host-control capability; do not deploy it in production. Replace it with a narrow provider-native operation and independent authorization/approval controls before any production recovery.

## Audit and limitations

Feedback, investigation, simulation, and recovery events are persisted with actor and event details. This database audit trail is not immutable or tamper-proof; external append-only storage, access monitoring, backup, and retention controls remain deployment requirements. OIDC provider configuration, production key rotation behavior, CORS deployment origins, and container network exposure have not been verified in a live deployment.
