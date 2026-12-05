from pathlib import Path

from sqlalchemy import create_engine, inspect, text

from backend.database import Base, migrate_schema
from backend.models import SchemaVersion


def test_legacy_schema_migration_is_versioned_idempotent_and_preserves_rows(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE telemetry_observations ("
                "id INTEGER PRIMARY KEY, service_id VARCHAR(120) NOT NULL, host_id VARCHAR(120) NOT NULL, "
                "scope VARCHAR(16) NOT NULL DEFAULT 'unknown', metric_name VARCHAR(64) NOT NULL, "
                "metric_value FLOAT, unit VARCHAR(32) NOT NULL, timestamp DATETIME NOT NULL, "
                "data_source VARCHAR(40) NOT NULL, collection_interval_seconds FLOAT NOT NULL, "
                "observation_status VARCHAR(16) NOT NULL DEFAULT 'on_time', ingested_at DATETIME NOT NULL, "
                "CONSTRAINT uq_telemetry_observation_identity "
                "UNIQUE (service_id, host_id, metric_name, timestamp, data_source))"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE metric_samples ("
                "id INTEGER PRIMARY KEY, timestamp DATETIME NOT NULL, cpu_percent FLOAT NOT NULL, "
                "memory_percent FLOAT NOT NULL, api_latency_ms FLOAT NOT NULL, error_rate FLOAT NOT NULL, "
                "request_rate FLOAT NOT NULL, active_connections INTEGER, restart_count INTEGER, "
                "telemetry_scope VARCHAR(32) NOT NULL DEFAULT 'host', anomaly BOOLEAN NOT NULL DEFAULT 0, "
                "anomaly_score FLOAT, detector_status VARCHAR(32) NOT NULL DEFAULT 'warming_up', "
                "detector_method VARCHAR(40) NOT NULL DEFAULT 'warmup_thresholds', baseline_samples INTEGER NOT NULL DEFAULT 0)"
            )
        )
        connection.execute(
            text(
                "CREATE TABLE ml_predictions ("
                "id INTEGER PRIMARY KEY, timestamp DATETIME NOT NULL, data_source VARCHAR(16) NOT NULL, "
                "metrics JSON NOT NULL, is_anomaly BOOLEAN NOT NULL, anomaly_score FLOAT, "
                "model_status VARCHAR(32) NOT NULL, method VARCHAR(40) NOT NULL, incident_id INTEGER)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO metric_samples "
                "(id, timestamp, cpu_percent, memory_percent, api_latency_ms, error_rate, request_rate) "
                "VALUES (7, '2026-01-01T00:00:00', 12, 34, 56, 0, 1)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO telemetry_observations "
                "(id, service_id, host_id, scope, metric_name, metric_value, unit, timestamp, data_source, "
                "collection_interval_seconds, observation_status, ingested_at) "
                "VALUES (9, 'orders', 'host-a', 'host', 'cpu_utilization', 12, '%', "
                "'2026-01-01T00:00:00', 'prometheus', 30, 'on_time', '2026-01-01T00:00:01')"
            )
        )

    Base.metadata.create_all(engine)
    assert migrate_schema(engine) == 8
    columns = {column["name"] for column in inspect(engine).get_columns("metric_samples")}
    assert {
        "probe_latency_ms",
        "probe_status_code",
        "ml_model_anomaly",
        "ml_anomaly_score",
        "ml_model_status",
        "order_metrics_available",
    } <= columns
    prediction_columns = {column["name"] for column in inspect(engine).get_columns("ml_predictions")}
    assert "model_version" in prediction_columns

    assert migrate_schema(engine) == 8
    assert "ix_telemetry_service_metric_time" in {
        index["name"] for index in inspect(engine).get_indexes("telemetry_observations")
    }
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM metric_samples WHERE id=7")).scalar_one() == 1
        assert connection.execute(text("SELECT COUNT(*) FROM schema_versions")).scalar_one() == 8
        assert connection.execute(text("SELECT applied_at FROM schema_versions WHERE version=8")).scalar_one() is not None
        assert {"adaptive_baseline_versions", "adaptive_drift_events"} <= set(inspect(engine).get_table_names())
        assert connection.execute(
            text("SELECT metric_value FROM telemetry_observations WHERE id=9")
        ).scalar_one() == 12
        connection.execute(
            text(
                "INSERT INTO telemetry_observations "
                "(service_id, host_id, scope, metric_name, metric_value, unit, timestamp, data_source, "
                "collection_interval_seconds, observation_status, ingested_at) "
                "VALUES ('orders', 'host-a', 'container', 'cpu_utilization', 22, '%', "
                "'2026-01-01T00:00:00', 'prometheus', 30, 'on_time', '2026-01-01T00:00:01')"
            )
        )
        assert connection.execute(
            text("SELECT COUNT(*) FROM telemetry_observations WHERE metric_name='cpu_utilization'")
        ).scalar_one() == 2
    engine.dispose()


def test_new_databases_can_record_the_current_schema_version(tmp_path: Path) -> None:
    from backend.database import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    Base.metadata.create_all(engine)
    assert migrate_schema(engine) == 8
    assert SchemaVersion.__table__.name in inspect(engine).get_table_names()
    engine.dispose()
