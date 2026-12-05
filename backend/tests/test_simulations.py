from fastapi.testclient import TestClient

from backend import order_api


def test_all_bounded_failure_scenarios_can_be_activated(monkeypatch) -> None:
    monkeypatch.setenv("SENTINEL_ENABLE_SIMULATION", "true")
    client = TestClient(order_api.app)
    for scenario in ("cpu", "memory", "api-failure", "latency", "database-failure"):
        response = client.post("/admin/simulate", json={"scenario": scenario, "duration_seconds": 1})
        assert response.status_code == 200
        assert response.json()["scenario"] == scenario
        with order_api._lock:
            order_api._state.update(scenario=None, expires_at=0.0, memory=None)


def test_failure_scenario_input_is_allowlisted() -> None:
    client = TestClient(order_api.app)
    response = client.post("/admin/simulate", json={"scenario": "run-shell", "duration_seconds": 1})
    assert response.status_code == 422


def test_failure_simulation_is_disabled_by_default(monkeypatch) -> None:
    monkeypatch.delenv("SENTINEL_ENABLE_SIMULATION", raising=False)
    response = TestClient(order_api.app).post(
        "/admin/simulate",
        json={"scenario": "cpu", "duration_seconds": 1},
    )
    assert response.status_code == 403