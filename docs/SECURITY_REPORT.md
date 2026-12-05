# Security Report

**Scope:** code/configuration review and automated local tests. A deployed environment, production identity provider, and live recovery path were not available for verification.

## Implemented controls

- Protected API routes verify OIDC RS256 access tokens using issuer, audience, subject, issued-at/expiry policy, and a configured roles claim.
- Viewer, operator, and administrator roles are enforced; writes and recovery require operator privileges, while retention pruning requires administrator privileges.
- Missing OIDC configuration fails closed. Issuer and JWKS URLs require HTTPS except localhost.
- Access-token identity, not a caller-supplied label, is used for actor attribution. Token values and passwords are not intentionally logged.
- CORS origins are explicit; wildcard origins are rejected. Compose application ports bind to loopback and database/exporter services are internal.
- Recovery is disabled by default and constrained to an approved fixed test-container restart in local test mode. No arbitrary shell execution is supported.
- `.env` is ignored; `.env.example` contains placeholders. The dashboard's manually supplied token is held in page memory.

## Verification

The backend suite passed twice consecutively (**66 tests per run**), including OIDC signature/claim/role validation and recovery-safety tests. These automated tests do not verify a production IdP, browser token lifecycle, deployment CORS policy, external audit durability, or a live restart.

## Residual risks

- The Docker socket proxy remains privileged host control and is unsuitable for production.
- The database audit trail is mutable and is not tamper-proof or immutable.
- The dashboard is not a complete hosted OIDC login/token lifecycle implementation.
- Production key rotation, secret-manager integration, PostgreSQL access policy, external audit retention, backup/restore, and network policy remain deployment responsibilities.
- No internet-facing deployment or independent penetration test has been performed.

See [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md) for the architecture and environment variables.
