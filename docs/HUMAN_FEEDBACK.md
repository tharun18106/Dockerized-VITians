# Human Feedback and Audit

## Review workflow

Authorized callers submit feedback for a persisted shadow prediction with one of:

- `true_positive`
- `false_positive`
- `missed_incident`
- `uncertain`
- `under_investigation`

The record links the prediction and original source observation, retains a source-value snapshot, reviewer ID when provided, UTC review timestamp, optional incident reference, and supporting evidence. The database prevents a second feedback record for the same prediction. Duplicate submissions return a conflict rather than silently replacing the audit record. CSV export provides an auditable review dataset.

Feedback writes require a verified OIDC access token with the operator role. The API records the token's validated subject as the reviewer; body-supplied identity labels are ignored. The identity provider is responsible for password handling and token issuance. Sentinel validates issuer, audience, signature, expiration, and a configurable role claim; it does not provide login, refresh tokens, user provisioning, or identity-provider key management.

## Label integrity

Feedback is human input, not automatically verified ground truth. It is not automatically used to fit, tune, or replace a model. `uncertain` and `under_investigation` are excluded from confirmed event metrics. A false positive describes a reviewed prediction, while a missed incident can exist without any prediction and therefore does not have a source prediction link. Keep corroborating incident evidence and review disagreements; do not convert unresolved feedback into training labels.

The dashboard accepts an OIDC access token in memory for the current page session. API clients can submit feedback against a prediction ID. Broader incident discovery and explicit missed-incident authoring are not yet a complete case-management workflow. Configure protected audit-log storage, backups, retention, and provider-side MFA/credential policies before operational use.
