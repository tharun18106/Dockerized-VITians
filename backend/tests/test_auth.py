import time
from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from backend import auth, main


@pytest.fixture
def oidc(monkeypatch):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    monkeypatch.setenv("SENTINEL_OIDC_ISSUER", "https://identity.example.test/")
    monkeypatch.setenv("SENTINEL_OIDC_AUDIENCE", "sentinel-api")
    monkeypatch.setenv("SENTINEL_OIDC_JWKS_URL", "https://identity.example.test/.well-known/jwks.json")
    monkeypatch.setenv("SENTINEL_OIDC_ROLES_CLAIM", "roles")
    monkeypatch.setenv("SENTINEL_OIDC_MAX_TOKEN_LIFETIME_SECONDS", "3600")
    monkeypatch.setattr(
        auth,
        "_jwks_client",
        lambda _: SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=public_key)),
    )

    def issue_token(roles: list[str], *, lifetime: int = 300, subject: str = "user-123") -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iss": "https://identity.example.test/",
                "aud": "sentinel-api",
                "sub": subject,
                "iat": now,
                "exp": now + lifetime,
                "roles": roles,
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "test-key"},
        )

    return issue_token


def test_oidc_access_tokens_validate_signature_issuer_audience_expiry_and_role(oidc) -> None:
    principal = auth.authenticate_access_token(oidc(["operator"]))
    assert principal.subject == "user-123"
    assert principal.roles == frozenset({"operator"})

    with pytest.raises(HTTPException) as expired:
        auth.authenticate_access_token(oidc(["operator"], lifetime=-90))
    assert expired.value.status_code == 401

    with pytest.raises(HTTPException) as too_long:
        auth.authenticate_access_token(oidc(["operator"], lifetime=3601))
    assert too_long.value.status_code == 401

    with pytest.raises(HTTPException) as no_role:
        auth.authenticate_access_token(oidc(["unrecognized"]))
    assert no_role.value.status_code == 403


def test_oidc_configuration_fails_closed_when_missing(monkeypatch) -> None:
    for key in ("SENTINEL_OIDC_ISSUER", "SENTINEL_OIDC_AUDIENCE", "SENTINEL_OIDC_JWKS_URL"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(HTTPException) as error:
        auth.authenticate_access_token("not-a-token")
    assert error.value.status_code == 503


def test_viewer_can_read_but_cannot_write_or_execute_operator_actions(oidc, monkeypatch) -> None:
    monkeypatch.setenv("SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS", "0")
    viewer_token = oidc(["viewer"])
    operator_token = oidc(["operator"])
    administrator_token = oidc(["administrator"])
    with TestClient(main.app) as client:
        assert client.get("/api/ml/status").status_code == 401
        assert client.get("/api/adaptive/status").status_code == 401
        assert client.get("/api/adaptive/drift-events").status_code == 401
        read_response = client.get(
            "/api/ml/status",
            headers={"Authorization": f"Bearer {viewer_token}"},
        )
        assert read_response.status_code == 200
        assert client.get(
            "/api/adaptive/status",
            headers={"Authorization": f"Bearer {viewer_token}"},
        ).status_code == 200
        assert client.post(
            "/api/adaptive/baselines/candidates",
            headers={"Authorization": f"Bearer {viewer_token}"},
        ).status_code == 403
        write_response = client.post(
            "/api/ml/predict",
            headers={"Authorization": f"Bearer {viewer_token}"},
            json={"cpu_percent": 20},
        )
        assert write_response.status_code == 403
        operator_action = client.post(
            "/api/analyze",
            headers={"Authorization": "Bearer " + operator_token},
            json={"input": "review this signal"},
        )
        assert operator_action.status_code == 200
        administrator_action = client.post(
            "/api/analyze",
            headers={"Authorization": "Bearer " + administrator_token},
            json={"input": "review this signal"},
        )
        assert administrator_action.status_code == 200
        feedback_write = client.post(
            "/api/feedback",
            headers={"Authorization": f"Bearer {viewer_token}"},
            json={
                "classification": "missed_incident",
                "incident_reference": "INC-viewer",
                "idempotency_key": "viewer-feedback-key",
            },
        )
        assert feedback_write.status_code == 403
        admin_action = client.post(
            "/api/admin/retention/prune",
            headers={"Authorization": f"Bearer {oidc(['operator'])}"},
            json={"confirm": False},
        )
        assert admin_action.status_code == 403
        expired_response = client.get(
            "/api/ml/status",
            headers={"Authorization": f"Bearer {oidc(['viewer'], lifetime=-90)}"},
        )
        assert expired_response.status_code == 401


def test_untrusted_cors_origins_are_not_granted_access(oidc, monkeypatch) -> None:
    monkeypatch.setenv("SENTINEL_PROMETHEUS_POLL_INTERVAL_SECONDS", "0")
    with TestClient(main.app) as client:
        response = client.options(
            "/api/ml/status",
            headers={
                "Origin": "https://attacker.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
    assert "access-control-allow-origin" not in response.headers
