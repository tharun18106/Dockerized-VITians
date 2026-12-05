import os
from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Engine, MetaData, create_engine, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
DEFAULT_DATABASE = Path(__file__).resolve().parent / "sentinel.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DEFAULT_DATABASE.as_posix()}")
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def migrate_schema(target_engine: Engine = engine) -> int:
    """Apply monotonic, non-destructive compatibility migrations and return the version."""
    try:
        from .models import (
            AdaptiveBaselineVersion,
            AdaptiveDriftEvent,
            IncidentTelemetryEvidence,
            SchemaVersion,
            TelemetryObservation,
            utc_now,
        )
    except ImportError:
        from models import (
            AdaptiveBaselineVersion,
            AdaptiveDriftEvent,
            IncidentTelemetryEvidence,
            SchemaVersion,
            TelemetryObservation,
            utc_now,
        )

    version_table = SchemaVersion.__table__
    version_table.create(bind=target_engine, checkfirst=True)
    with target_engine.begin() as connection:
        current_version = connection.execute(select(version_table.c.version).order_by(version_table.c.version.desc()).limit(1)).scalar_one_or_none() or 0
        if current_version > 8:
            raise RuntimeError(f"Database schema version {current_version} is newer than this application supports")
        if current_version < 1:
            inspector = inspect(connection)
            metric_columns = {column["name"] for column in inspector.get_columns("metric_samples")}
            metric_migrations = (
                ("probe_latency_ms", "FLOAT NOT NULL DEFAULT 0"),
                ("probe_status_code", "INTEGER"),
                ("ml_model_anomaly", "BOOLEAN NOT NULL DEFAULT 0"),
                ("ml_anomaly_score", "FLOAT"),
                ("ml_model_status", "VARCHAR(32) NOT NULL DEFAULT 'unavailable'"),
            )
            for column, definition in metric_migrations:
                if column not in metric_columns:
                    connection.execute(text(f"ALTER TABLE metric_samples ADD COLUMN {column} {definition}"))
            prediction_columns = {column["name"] for column in inspect(connection).get_columns("ml_predictions")}
            if "model_version" not in prediction_columns:
                connection.execute(
                    text("ALTER TABLE ml_predictions ADD COLUMN model_version VARCHAR(80) NOT NULL DEFAULT 'unknown'")
                )
            connection.execute(
                version_table.insert().values(version=1, applied_at=utc_now())
            )
            current_version = 1
        if current_version < 2:
            IncidentTelemetryEvidence.__table__.create(bind=connection, checkfirst=True)
            connection.execute(
                version_table.insert().values(version=2, applied_at=utc_now())
            )
            current_version = 2
        if current_version < 3:
            for table in Base.metadata.tables.values():
                for index in table.indexes:
                    index.create(bind=connection, checkfirst=True)
            connection.execute(
                version_table.insert().values(version=3, applied_at=utc_now())
            )
            current_version = 3
        if current_version < 4:
            metric_columns = {column["name"] for column in inspect(connection).get_columns("metric_samples")}
            if "order_metrics_available" not in metric_columns:
                connection.execute(
                    text("ALTER TABLE metric_samples ADD COLUMN order_metrics_available BOOLEAN NOT NULL DEFAULT 1")
                )
            connection.execute(
                version_table.insert().values(version=4, applied_at=utc_now())
            )
            current_version = 4
        if current_version < 5:
            AdaptiveBaselineVersion.__table__.create(bind=connection, checkfirst=True)
            AdaptiveDriftEvent.__table__.create(bind=connection, checkfirst=True)
            for table in (AdaptiveBaselineVersion.__table__, AdaptiveDriftEvent.__table__):
                for index in table.indexes:
                    index.create(bind=connection, checkfirst=True)
            connection.execute(
                version_table.insert().values(version=5, applied_at=utc_now())
            )
            current_version = 5
        if current_version < 6:
            telemetry_columns = {column["name"] for column in inspect(connection).get_columns("telemetry_observations")}
            if "scope" not in telemetry_columns:
                connection.execute(
                    text("ALTER TABLE telemetry_observations ADD COLUMN scope VARCHAR(16) NOT NULL DEFAULT 'unknown'")
                )
            drift_columns = {column["name"] for column in inspect(connection).get_columns("adaptive_drift_events")}
            if "scope" not in drift_columns:
                connection.execute(
                    text("ALTER TABLE adaptive_drift_events ADD COLUMN scope VARCHAR(16) NOT NULL DEFAULT 'unknown'")
                )
            connection.execute(
                version_table.insert().values(version=6, applied_at=utc_now())
            )
            current_version = 6
        if current_version < 7:
            if target_engine.dialect.name == "sqlite":
                observation_table = TelemetryObservation.__table__
                temporary_table = observation_table.to_metadata(
                    MetaData(),
                    name="telemetry_observations_scope_v7",
                )
                preparer = connection.dialect.identifier_preparer
                for index in observation_table.indexes:
                    connection.execute(
                        text(f"DROP INDEX IF EXISTS {preparer.quote(index.name)}")
                    )
                temporary_table.create(bind=connection)
                column_names = [column.name for column in observation_table.columns]
                quoted_columns = ", ".join(preparer.quote(name) for name in column_names)
                connection.execute(
                    text(
                        f"INSERT INTO {preparer.quote(temporary_table.name)} ({quoted_columns}) "
                        f"SELECT {quoted_columns} FROM {preparer.quote(observation_table.name)}"
                    )
                )
                connection.execute(text(f"DROP TABLE {preparer.quote(observation_table.name)}"))
                connection.execute(
                    text(
                        f"ALTER TABLE {preparer.quote(temporary_table.name)} "
                        f"RENAME TO {preparer.quote(observation_table.name)}"
                    )
                )
            elif target_engine.dialect.name == "postgresql":
                connection.execute(
                    text(
                        "ALTER TABLE telemetry_observations "
                        "DROP CONSTRAINT IF EXISTS uq_telemetry_observation_identity"
                    )
                )
                connection.execute(
                    text(
                        "ALTER TABLE telemetry_observations "
                        "ADD CONSTRAINT uq_telemetry_observation_identity "
                        "UNIQUE (service_id, host_id, scope, metric_name, timestamp, data_source)"
                    )
                )
            else:
                raise RuntimeError(
                    "Schema migration 7 only supports SQLite and PostgreSQL databases"
                )
            connection.execute(
                version_table.insert().values(version=7, applied_at=utc_now())
            )
            current_version = 7
        if current_version < 8:
            drift_columns = {column["name"] for column in inspect(connection).get_columns("adaptive_drift_events")}
            if "baseline_version" not in drift_columns:
                connection.execute(
                    text("ALTER TABLE adaptive_drift_events ADD COLUMN baseline_version VARCHAR(80)")
                )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_adaptive_drift_unique_event "
                    "ON adaptive_drift_events (service_id, host_id, scope, metric_name, timestamp, source)"
                )
            )
            connection.execute(
                version_table.insert().values(version=8, applied_at=utc_now())
            )
            current_version = 8
    return current_version