from datetime import datetime, timedelta, timezone

import pytest

from backend.recovery import (
    ALLOWLISTED_ACTIONS,
    build_recovery_recommendation,
    validate_approval_request,
    verify_post_recovery,
)


def test_recovery_recommendation_includes_benefits_risks_and_rollback() -> None:
    rec = build_recovery_recommendation(
        {
            "id": 1,
            "service": "order-api",
            "kind": "api_failure",
            "root_cause": "5xx errors",
            "evidence": {"observations": [{"metric_name": "http_error_rate"}]},
        }
    )
    assert rec["autonomous_recovery_enabled"] is False
    assert rec["dry_run_default"] is True
    assert rec["allowlisted_actions"] == sorted(ALLOWLISTED_ACTIONS)
    item = rec["recommendations"][0]
    assert item["execution_available"] is False
    assert item["expected_benefits"]
    assert item["risks"]
    assert item["prerequisites"]
    assert item["rollback_strategy"]


def test_disallowed_action_and_expired_approval_are_rejected() -> None:
    with pytest.raises(ValueError, match="allowlist"):
        validate_approval_request(action="rm_rf_root", expires_at=None)

    expired = datetime.now(timezone.utc) - timedelta(seconds=10)
    with pytest.raises(ValueError, match="expired"):
        validate_approval_request(action="restart_authorized_test_container", expires_at=expired)


def test_post_recovery_verification_handles_success_failure_and_stale_telemetry() -> None:
    ok = verify_post_recovery(
        before={"cpu_percent": 90},
        after={"cpu_percent": 25, "memory_percent": 40, "error_rate": 0.0, "api_latency_ms": 50.0},
        health_data={"status": "healthy", "database": "healthy"},
        telemetry_fresh=True,
    )
    assert ok["outcome"] == "successful"
    assert ok["rollback_recommended"] is False

    failed = verify_post_recovery(
        before={"cpu_percent": 90},
        after={"cpu_percent": 92, "memory_percent": 40, "error_rate": 10.0, "api_latency_ms": 2500.0},
        health_data={"status": "degraded", "database": "healthy"},
        telemetry_fresh=True,
    )
    assert failed["outcome"] == "unsuccessful"
    assert failed["rollback_recommended"] is True

    stale = verify_post_recovery(
        before={"cpu_percent": 90},
        after={"cpu_percent": 20, "memory_percent": 40, "error_rate": 0.0, "api_latency_ms": 20.0},
        health_data={"status": "healthy", "database": "healthy"},
        telemetry_fresh=False,
    )
    assert stale["outcome"] == "inconclusive"
    assert stale["rollback_recommended"] is True
