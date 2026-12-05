# Database Reliability

## Schema and migrations

The application creates missing tables and applies monotonic schema versions at startup:

1. Version 1 adds compatibility columns to existing metric/prediction tables.
2. Version 2 creates incident-to-telemetry evidence links.
3. Version 3 creates model-declared indexes that may be missing from existing tables.

The migration path does not intentionally drop tables or rows. Existing metric samples are tested for preservation and the migration is idempotent. Foreign keys maintain prediction/observation and incident/evidence relationships. Natural-key and unique indexes prevent duplicate observations, shadow predictions, and feedback records.

Validate locally:

```powershell
python -m pytest -q backend/tests/test_database_migrations.py backend/tests/test_shadow_telemetry.py
```

The migration tests use temporary SQLite databases. They do not prove PostgreSQL restart/upgrade behavior; run staged backup-and-restore tests against the actual deployment database before release.

## Retention

`SENTINEL_TELEMETRY_RETENTION_DAYS` defaults to disabled (`0`). The administrator-only prune endpoint requires a configured period of at least 30 days and defaults to dry-run. A confirmed prune removes expired normalized observations and their predictions, unlinks but preserves feedback snapshots, removes expired incident-evidence link rows, and leaves incidents and audit events in place. The response and audit event report affected counts. Do not enable pruning until the policy, legal requirements, and backups are reviewed.

## Backup and restore runbook

For the local Compose PostgreSQL service, create and verify a protected dump before upgrades or retention changes:

```powershell
docker compose exec -T database pg_dump -U sentinel -d sentinel -Fc -f /tmp/sentinel-backup.dump
docker cp sentinel-database:/tmp/sentinel-backup.dump .\sentinel-backup.dump
docker cp .\sentinel-backup.dump sentinel-database:/tmp/sentinel-backup.dump
docker compose exec -T database pg_restore --list /tmp/sentinel-backup.dump
```

For a restore drill, create a separate empty test database, copy the dump into the container, then run `docker compose exec -T database pg_restore -U sentinel -d sentinel_restore_test /tmp/sentinel-backup.dump`. Confirm the target database name before any restore; never restore over the active database as an unreviewed operation. The repository does not automate backups, encryption-at-rest, offsite copies, restore drills, or point-in-time recovery.

## Restart and integrity gaps

PostgreSQL and Prometheus use named persistent volumes and Compose health checks. Service restart persistence, database restart recovery, backup restoration, PostgreSQL migration execution, and production retention scheduling remain unverified until run with Docker and a disposable test database.
