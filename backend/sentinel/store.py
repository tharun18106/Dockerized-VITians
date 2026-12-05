from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any
import uuid


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


DB_PATH = Path(__file__).resolve().parent / "sentinel.db"


class SentinelStore:
    """SQLite-backed store for incidents, audit logs, and learned operational knowledge base."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.autonomous_mode: bool = True
        self._init_db()
        self.incidents: list[dict[str, Any]] = self._load_incidents()
        self.audit_log: list[dict[str, Any]] = self._load_audit()
        self.knowledge_base: list[dict[str, Any]] = self._load_kb()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    details TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_base (
                    id TEXT PRIMARY KEY,
                    pattern TEXT NOT NULL,
                    root_service TEXT NOT NULL,
                    action TEXT NOT NULL,
                    success_count INTEGER NOT NULL,
                    last_used TEXT NOT NULL
                );
                """
            )
            kb_count = conn.execute("SELECT COUNT(*) FROM knowledge_base").fetchone()[0]
            if kb_count == 0:
                seeds = [
                    (
                        "kb-seed-1",
                        "HTTP 502 / unhandled exceptions immediately following release bump",
                        "orders-api",
                        "rollback_deploy",
                        3,
                        "2026-12-01T09:00:00+00:00",
                    ),
                    (
                        "kb-seed-2",
                        "Postgres connection slots exhausted causing upstream orders-api timeouts",
                        "postgres-db",
                        "reset_db_pool",
                        2,
                        "2026-12-03T14:20:00+00:00",
                    ),
                ]
                conn.executemany(
                    "INSERT INTO knowledge_base (id, pattern, root_service, action, success_count, last_used) VALUES (?, ?, ?, ?, ?, ?)",
                    seeds,
                )

    def _load_incidents(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM incidents ORDER BY created_at DESC LIMIT 30"
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def _load_audit(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, timestamp, actor, action, target, outcome, details FROM audit_log ORDER BY timestamp DESC LIMIT 50"
            ).fetchall()
        return [dict(r) for r in rows]

    def _load_kb(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, pattern, root_service, action, success_count, last_used FROM knowledge_base ORDER BY success_count DESC, last_used DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def save_incident(self, inc: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO incidents (id, created_at, updated_at, status, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    status = excluded.status,
                    payload_json = excluded.payload_json
                """,
                (inc["id"], inc["created_at"], inc["updated_at"], inc["status"], json.dumps(inc)),
            )

    def add_audit(self, actor: str, action: str, target: str, outcome: str, details: str = "") -> None:
        entry = {
            "id": str(uuid.uuid4())[:8],
            "timestamp": now_iso(),
            "actor": actor,
            "action": action,
            "target": target,
            "outcome": outcome,
            "details": details,
        }
        self.audit_log.insert(0, entry)
        if len(self.audit_log) > 100:
            del self.audit_log[100:]
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_log (id, timestamp, actor, action, target, outcome, details) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    entry["id"],
                    entry["timestamp"],
                    entry["actor"],
                    entry["action"],
                    entry["target"],
                    entry["outcome"],
                    entry["details"],
                ),
            )

    def find_active_incident(self) -> dict[str, Any] | None:
        for inc in self.incidents:
            if inc["status"] in {"detected", "awaiting_approval", "remediating", "verification_failed"}:
                return inc
        return None

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        for inc in self.incidents:
            if inc["id"] == incident_id:
                return inc
        return None

    def create_incident(self, anomalies: list[dict[str, Any]], rca: dict[str, Any]) -> dict[str, Any]:
        ts = now_iso()
        inc = {
            "id": f"INC-{str(uuid.uuid4())[:6].upper()}",
            "created_at": ts,
            "updated_at": ts,
            "resolved_at": None,
            "mttr_seconds": None,
            "status": "awaiting_approval" if rca["requires_approval"] else "detected",
            "severity": "critical" if any(a["severity"] == "critical" for a in anomalies) else "high",
            "priority": rca.get("priority", "P1"),
            "anomalies": anomalies,
            "rca": rca,
            "executed_action": None,
            "verification": None,
            "timeline": [
                {
                    "timestamp": ts,
                    "stage": "detection",
                    "message": f"Observer Agent flagged {len(anomalies)} anomalous signals; correlated to {rca['root_service']}.",
                },
                {
                    "timestamp": ts,
                    "stage": "rca",
                    "message": f"Investigator Agent ({rca['model_used']}, {int(rca['confidence'] * 100)}% conf): {rca['root_cause']}",
                },
            ],
        }
        self.incidents.insert(0, inc)
        self.save_incident(inc)
        return inc

    def record_resolution(self, root_service: str, pattern: str, action: str) -> None:
        ts = now_iso()
        for entry in self.knowledge_base:
            if entry["root_service"] == root_service and entry["action"] == action:
                entry["success_count"] += 1
                entry["last_used"] = ts
                with self._conn() as conn:
                    conn.execute(
                        "UPDATE knowledge_base SET success_count = ?, last_used = ? WHERE id = ?",
                        (entry["success_count"], ts, entry["id"]),
                    )
                return

        new_entry = {
            "id": f"kb-{str(uuid.uuid4())[:6]}",
            "pattern": pattern[:140],
            "root_service": root_service,
            "action": action,
            "success_count": 1,
            "last_used": ts,
        }
        self.knowledge_base.insert(0, new_entry)
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO knowledge_base (id, pattern, root_service, action, success_count, last_used) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    new_entry["id"],
                    new_entry["pattern"],
                    new_entry["root_service"],
                    new_entry["action"],
                    new_entry["success_count"],
                    new_entry["last_used"],
                ),
            )

    def get_stats(self) -> dict[str, Any]:
        active = sum(
            1
            for i in self.incidents
            if i["status"] in {"detected", "awaiting_approval", "remediating", "verification_failed"}
        )
        resolved = [i for i in self.incidents if i["status"] == "resolved"]
        mttrs = [i["mttr_seconds"] for i in resolved if isinstance(i.get("mttr_seconds"), (int, float))]
        avg_mttr = round(sum(mttrs) / len(mttrs), 1) if mttrs else 0.0
        # Assume each automated recovery saves ~18 min of manual SRE triage at ~$4.50/min downtime
        est_savings = sum(i.get("rca", {}).get("estimated_savings_usd", 65) for i in resolved)
        return {
            "active_incidents": active,
            "resolved_incidents": len(resolved),
            "avg_mttr_seconds": avg_mttr,
            "estimated_savings_usd": round(est_savings, 2),
        }


store = SentinelStore()
