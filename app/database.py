"""Async SQLite persistence layer for monitors, checks, incidents, and alerts."""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from app.config import DEFAULT_RETENTION_DAYS


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(dt: datetime | None = None) -> str:
    target = dt or utc_now()
    return target.astimezone(timezone.utc).isoformat()


def _percentile(sorted_values: list[float], pct: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    idx = (pct / 100.0) * (len(sorted_values) - 1)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(sorted_values[lo], 2)
    val = sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (idx - lo)
    return round(val, 2)


class Database:
    """Thread-safe async SQLite database manager."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(str(self.db_path))
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.execute("PRAGMA synchronous=NORMAL;")
        await self._create_schema()
        await self._seed_defaults()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def _create_schema(self) -> None:
        await self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS monitors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                method TEXT NOT NULL DEFAULT 'GET',
                interval_seconds INTEGER NOT NULL DEFAULT 60,
                timeout_seconds INTEGER NOT NULL DEFAULT 10,
                degraded_threshold_ms INTEGER NOT NULL DEFAULT 1500,
                expected_status INTEGER NOT NULL DEFAULT 200,
                follow_redirects INTEGER NOT NULL DEFAULT 1,
                keyword TEXT,
                headers_json TEXT NOT NULL DEFAULT '{}',
                body TEXT,
                verify_ssl INTEGER NOT NULL DEFAULT 1,
                is_paused INTEGER NOT NULL DEFAULT 0,
                tags_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS check_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
                checked_at TEXT NOT NULL,
                status TEXT NOT NULL,
                status_code INTEGER,
                response_time_ms REAL NOT NULL,
                dns_time_ms REAL,
                connect_time_ms REAL,
                tls_time_ms REAL,
                ttfb_time_ms REAL,
                transfer_time_ms REAL,
                content_length INTEGER,
                error_message TEXT,
                ssl_days_remaining INTEGER,
                ssl_issuer TEXT,
                ssl_subject TEXT,
                ssl_expires_at TEXT,
                redirect_count INTEGER NOT NULL DEFAULT 0,
                final_url TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_checks_monitor_time
                ON check_results(monitor_id, checked_at DESC);
            CREATE INDEX IF NOT EXISTS idx_checks_time
                ON check_results(checked_at DESC);

            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
                started_at TEXT NOT NULL,
                resolved_at TEXT,
                status TEXT NOT NULL DEFAULT 'ongoing',
                cause TEXT,
                duration_seconds REAL,
                acknowledged INTEGER NOT NULL DEFAULT 0
            );

            CREATE INDEX IF NOT EXISTS idx_incidents_monitor_status
                ON incidents(monitor_id, status);

            CREATE TABLE IF NOT EXISTS alert_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                channel_type TEXT NOT NULL,
                target TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                notify_on_down INTEGER NOT NULL DEFAULT 1,
                notify_on_recovery INTEGER NOT NULL DEFAULT 1,
                notify_on_degraded INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS alert_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER REFERENCES alert_channels(id) ON DELETE SET NULL,
                monitor_id INTEGER REFERENCES monitors(id) ON DELETE CASCADE,
                incident_id INTEGER REFERENCES incidents(id) ON DELETE SET NULL,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                success INTEGER NOT NULL,
                error_message TEXT,
                sent_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        await self.conn.commit()

    async def _seed_defaults(self) -> None:
        await self.conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
            ("retention_days", str(DEFAULT_RETENTION_DAYS)),
        )
        await self.conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
            ("ssl_warning_days", "14"),
        )
        if sys.platform == "win32":
            cursor = await self.conn.execute("SELECT COUNT(*) AS cnt FROM alert_channels")
            row = await cursor.fetchone()
            if row and row["cnt"] == 0:
                await self.conn.execute(
                    """
                    INSERT INTO alert_channels (
                        name, channel_type, target, enabled,
                        notify_on_down, notify_on_recovery, notify_on_degraded, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    ("Windows Desktop Toast", "desktop", "local-windows-toast", 1, 1, 1, 0, utc_iso()),
                )
        await self.conn.commit()

    def _row_to_monitor(self, row: aiosqlite.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "url": row["url"],
            "method": row["method"],
            "interval_seconds": row["interval_seconds"],
            "timeout_seconds": row["timeout_seconds"],
            "degraded_threshold_ms": row["degraded_threshold_ms"],
            "expected_status": row["expected_status"],
            "follow_redirects": bool(row["follow_redirects"]),
            "keyword": row["keyword"],
            "headers": json.loads(row["headers_json"] or "{}"),
            "body": row["body"],
            "verify_ssl": bool(row["verify_ssl"]),
            "is_paused": bool(row["is_paused"]),
            "tags": json.loads(row["tags_json"] or "[]"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    async def create_monitor(self, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_iso()
        cursor = await self.conn.execute(
            """
            INSERT INTO monitors (
                name, url, method, interval_seconds, timeout_seconds,
                degraded_threshold_ms, expected_status, follow_redirects,
                keyword, headers_json, body, verify_ssl, is_paused, tags_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                data["url"],
                data.get("method", "GET"),
                data.get("interval_seconds", 60),
                data.get("timeout_seconds", 10),
                data.get("degraded_threshold_ms", 1500),
                data.get("expected_status", 200),
                int(data.get("follow_redirects", True)),
                data.get("keyword"),
                json.dumps(data.get("headers", {})),
                data.get("body"),
                int(data.get("verify_ssl", True)),
                int(data.get("is_paused", False)),
                json.dumps(data.get("tags", [])),
                now,
                now,
            ),
        )
        await self.conn.commit()
        monitor = await self.get_monitor(cursor.lastrowid)
        assert monitor is not None
        return monitor

    async def get_monitor(self, monitor_id: int) -> dict[str, Any] | None:
        cursor = await self.conn.execute("SELECT * FROM monitors WHERE id = ?", (monitor_id,))
        row = await cursor.fetchone()
        if not row:
            return None
        return await self._enrich_monitor(self._row_to_monitor(row))

    async def list_monitors(self) -> list[dict[str, Any]]:
        cursor = await self.conn.execute("SELECT * FROM monitors ORDER BY id ASC")
        rows = await cursor.fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            results.append(await self._enrich_monitor(self._row_to_monitor(row)))
        return results

    async def list_active_monitors_raw(self) -> list[dict[str, Any]]:
        cursor = await self.conn.execute("SELECT * FROM monitors WHERE is_paused = 0 ORDER BY id ASC")
        rows = await cursor.fetchall()
        return [self._row_to_monitor(r) for r in rows]

    async def _enrich_monitor(self, monitor: dict[str, Any]) -> dict[str, Any]:
        mid = monitor["id"]
        cutoff_24h = utc_iso(utc_now() - timedelta(hours=24))

        cur = await self.conn.execute(
            """
            SELECT status, status_code, response_time_ms, checked_at, error_message, ssl_days_remaining
            FROM check_results
            WHERE monitor_id = ?
            ORDER BY id DESC
            LIMIT 36
            """,
            (mid,),
        )
        recent_rows = await cur.fetchall()

        if recent_rows:
            latest = recent_rows[0]
            monitor["current_status"] = latest["status"]
            monitor["last_checked_at"] = latest["checked_at"]
            monitor["last_response_time_ms"] = round(latest["response_time_ms"], 2)
            monitor["last_status_code"] = latest["status_code"]
            monitor["last_error"] = latest["error_message"]
            monitor["ssl_days_remaining"] = latest["ssl_days_remaining"]
            monitor["recent_bars"] = [
                {
                    "status": r["status"],
                    "response_time_ms": round(r["response_time_ms"], 2),
                    "checked_at": r["checked_at"],
                    "status_code": r["status_code"],
                }
                for r in reversed(recent_rows)
            ]
        else:
            monitor["current_status"] = "unknown"
            monitor["last_checked_at"] = None
            monitor["last_response_time_ms"] = None
            monitor["last_status_code"] = None
            monitor["last_error"] = None
            monitor["ssl_days_remaining"] = None
            monitor["recent_bars"] = []

        agg_cur = await self.conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status IN ('up', 'degraded') THEN 1 ELSE 0 END) AS ok_count,
                AVG(CASE WHEN status IN ('up', 'degraded') THEN response_time_ms END) AS avg_rt
            FROM check_results
            WHERE monitor_id = ? AND checked_at >= ?
            """,
            (mid, cutoff_24h),
        )
        agg = await agg_cur.fetchone()
        if agg and agg["total"] > 0:
            monitor["uptime_24h"] = round((agg["ok_count"] / agg["total"]) * 100.0, 2)
            monitor["avg_response_24h"] = round(agg["avg_rt"], 2) if agg["avg_rt"] is not None else None
        else:
            monitor["uptime_24h"] = None
            monitor["avg_response_24h"] = None
        return monitor

    async def update_monitor(self, monitor_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = await self.get_monitor(monitor_id)
        if not existing:
            return None

        field_map = {
            "name": "name",
            "url": "url",
            "method": "method",
            "interval_seconds": "interval_seconds",
            "timeout_seconds": "timeout_seconds",
            "degraded_threshold_ms": "degraded_threshold_ms",
            "expected_status": "expected_status",
            "keyword": "keyword",
            "body": "body",
        }
        updates: list[str] = []
        values: list[Any] = []

        for key, col in field_map.items():
            if key in patch:
                updates.append(f"{col} = ?")
                values.append(patch[key])

        for bool_key in ("follow_redirects", "verify_ssl", "is_paused"):
            if bool_key in patch and patch[bool_key] is not None:
                updates.append(f"{bool_key} = ?")
                values.append(int(bool(patch[bool_key])))

        if "headers" in patch and patch["headers"] is not None:
            updates.append("headers_json = ?")
            values.append(json.dumps(patch["headers"]))

        if "tags" in patch and patch["tags"] is not None:
            updates.append("tags_json = ?")
            values.append(json.dumps(patch["tags"]))

        if updates:
            updates.append("updated_at = ?")
            values.append(utc_iso())
            values.append(monitor_id)
            sql = f"UPDATE monitors SET {', '.join(updates)} WHERE id = ?"
            await self.conn.execute(sql, values)
            await self.conn.commit()

        return await self.get_monitor(monitor_id)

    async def delete_monitor(self, monitor_id: int) -> bool:
        cursor = await self.conn.execute("DELETE FROM monitors WHERE id = ?", (monitor_id,))
        await self.conn.commit()
        return cursor.rowcount > 0

    async def record_check(self, result: dict[str, Any]) -> dict[str, Any]:
        cursor = await self.conn.execute(
            """
            INSERT INTO check_results (
                monitor_id, checked_at, status, status_code, response_time_ms,
                dns_time_ms, connect_time_ms, tls_time_ms, ttfb_time_ms,
                transfer_time_ms, content_length, error_message,
                ssl_days_remaining, ssl_issuer, ssl_subject, ssl_expires_at,
                redirect_count, final_url
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                result["monitor_id"],
                result["checked_at"],
                result["status"],
                result.get("status_code"),
                result["response_time_ms"],
                result.get("dns_time_ms"),
                result.get("connect_time_ms"),
                result.get("tls_time_ms"),
                result.get("ttfb_time_ms"),
                result.get("transfer_time_ms"),
                result.get("content_length"),
                result.get("error_message"),
                result.get("ssl_days_remaining"),
                result.get("ssl_issuer"),
                result.get("ssl_subject"),
                result.get("ssl_expires_at"),
                result.get("redirect_count", 0),
                result.get("final_url"),
            ),
        )
        await self.conn.commit()
        saved = dict(result)
        saved["id"] = cursor.lastrowid
        return saved

    async def get_previous_check_status(self, monitor_id: int) -> str | None:
        cur = await self.conn.execute(
            "SELECT status FROM check_results WHERE monitor_id = ? ORDER BY id DESC LIMIT 1",
            (monitor_id,),
        )
        row = await cur.fetchone()
        return row["status"] if row else None

    async def get_monitor_checks(
        self, monitor_id: int, limit: int = 100, hours: int | None = None
    ) -> list[dict[str, Any]]:
        if hours is not None:
            cutoff = utc_iso(utc_now() - timedelta(hours=hours))
            cur = await self.conn.execute(
                """
                SELECT * FROM check_results
                WHERE monitor_id = ? AND checked_at >= ?
                ORDER BY id DESC LIMIT ?
                """,
                (monitor_id, cutoff, limit),
            )
        else:
            cur = await self.conn.execute(
                """
                SELECT * FROM check_results
                WHERE monitor_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (monitor_id, limit),
            )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def get_monitor_analytics(self, monitor_id: int) -> dict[str, Any]:
        now = utc_now()
        windows = {"24h": 24, "7d": 24 * 7, "30d": 24 * 30}
        uptime_stats: dict[str, float | None] = {}

        for label, hrs in windows.items():
            cutoff = utc_iso(now - timedelta(hours=hrs))
            cur = await self.conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status IN ('up', 'degraded') THEN 1 ELSE 0 END) AS ok_count
                FROM check_results
                WHERE monitor_id = ? AND checked_at >= ?
                """,
                (monitor_id, cutoff),
            )
            row = await cur.fetchone()
            if row and row["total"] > 0:
                uptime_stats[label] = round((row["ok_count"] / row["total"]) * 100.0, 2)
            else:
                uptime_stats[label] = None

        cutoff_24h = utc_iso(now - timedelta(hours=24))
        cur = await self.conn.execute(
            """
            SELECT response_time_ms, dns_time_ms, connect_time_ms, tls_time_ms, ttfb_time_ms, transfer_time_ms
            FROM check_results
            WHERE monitor_id = ? AND checked_at >= ? AND status IN ('up', 'degraded')
            """,
            (monitor_id, cutoff_24h),
        )
        rows = await cur.fetchall()
        rts = sorted([float(r["response_time_ms"]) for r in rows])

        def _avg_col(col: str) -> float | None:
            vals = [float(r[col]) for r in rows if r[col] is not None]
            return round(sum(vals) / len(vals), 2) if vals else None

        latest_ssl_cur = await self.conn.execute(
            """
            SELECT ssl_days_remaining, ssl_issuer, ssl_subject, ssl_expires_at
            FROM check_results
            WHERE monitor_id = ? AND ssl_expires_at IS NOT NULL
            ORDER BY id DESC LIMIT 1
            """,
            (monitor_id,),
        )
        ssl_row = await latest_ssl_cur.fetchone()

        return {
            "uptime": uptime_stats,
            "latency": {
                "sample_count": len(rts),
                "min_ms": round(rts[0], 2) if rts else None,
                "max_ms": round(rts[-1], 2) if rts else None,
                "avg_ms": round(sum(rts) / len(rts), 2) if rts else None,
                "p50_ms": _percentile(rts, 50),
                "p95_ms": _percentile(rts, 95),
                "p99_ms": _percentile(rts, 99),
            },
            "phase_averages_ms": {
                "dns": _avg_col("dns_time_ms"),
                "connect": _avg_col("connect_time_ms"),
                "tls": _avg_col("tls_time_ms"),
                "ttfb": _avg_col("ttfb_time_ms"),
                "transfer": _avg_col("transfer_time_ms"),
            },
            "ssl": dict(ssl_row) if ssl_row else None,
        }

    async def get_open_incident(self, monitor_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            "SELECT * FROM incidents WHERE monitor_id = ? AND status = 'ongoing' ORDER BY id DESC LIMIT 1",
            (monitor_id,),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def create_incident(self, monitor_id: int, cause: str | None) -> dict[str, Any]:
        now = utc_iso()
        cur = await self.conn.execute(
            """
            INSERT INTO incidents (monitor_id, started_at, status, cause, acknowledged)
            VALUES (?, ?, 'ongoing', ?, 0)
            """,
            (monitor_id, now, cause),
        )
        await self.conn.commit()
        row_cur = await self.conn.execute("SELECT * FROM incidents WHERE id = ?", (cur.lastrowid,))
        row = await row_cur.fetchone()
        assert row is not None
        res = dict(row)
        res["acknowledged"] = bool(res["acknowledged"])
        return res

    async def resolve_open_incident(self, monitor_id: int) -> dict[str, Any] | None:
        open_inc = await self.get_open_incident(monitor_id)
        if not open_inc:
            return None
        resolved_at = utc_now()
        started_dt = datetime.fromisoformat(open_inc["started_at"])
        duration = max(0.0, (resolved_at - started_dt).total_seconds())
        await self.conn.execute(
            """
            UPDATE incidents
            SET resolved_at = ?, status = 'resolved', duration_seconds = ?
            WHERE id = ?
            """,
            (utc_iso(resolved_at), round(duration, 2), open_inc["id"]),
        )
        await self.conn.commit()
        cur = await self.conn.execute("SELECT * FROM incidents WHERE id = ?", (open_inc["id"],))
        row = await cur.fetchone()
        assert row is not None
        res = dict(row)
        res["acknowledged"] = bool(res["acknowledged"])
        return res

    async def list_incidents(
        self, monitor_id: int | None = None, status: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if monitor_id is not None:
            clauses.append("i.monitor_id = ?")
            params.append(monitor_id)
        if status in ("ongoing", "resolved"):
            clauses.append("i.status = ?")
            params.append(status)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        cur = await self.conn.execute(
            f"""
            SELECT i.*, m.name AS monitor_name, m.url AS monitor_url
            FROM incidents i
            JOIN monitors m ON m.id = i.monitor_id
            {where}
            ORDER BY i.id DESC
            LIMIT ?
            """,
            params,
        )
        rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["acknowledged"] = bool(item["acknowledged"])
            out.append(item)
        return out

    async def acknowledge_incident(self, incident_id: int) -> dict[str, Any] | None:
        await self.conn.execute("UPDATE incidents SET acknowledged = 1 WHERE id = ?", (incident_id,))
        await self.conn.commit()
        cur = await self.conn.execute(
            """
            SELECT i.*, m.name AS monitor_name, m.url AS monitor_url
            FROM incidents i JOIN monitors m ON m.id = i.monitor_id
            WHERE i.id = ?
            """,
            (incident_id,),
        )
        row = await cur.fetchone()
        if not row:
            return None
        res = dict(row)
        res["acknowledged"] = bool(res["acknowledged"])
        return res

    async def list_alert_channels(self) -> list[dict[str, Any]]:
        cur = await self.conn.execute("SELECT * FROM alert_channels ORDER BY id ASC")
        rows = await cur.fetchall()
        return [self._row_to_channel(r) for r in rows]

    def _row_to_channel(self, row: aiosqlite.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "channel_type": row["channel_type"],
            "target": row["target"],
            "enabled": bool(row["enabled"]),
            "notify_on_down": bool(row["notify_on_down"]),
            "notify_on_recovery": bool(row["notify_on_recovery"]),
            "notify_on_degraded": bool(row["notify_on_degraded"]),
            "created_at": row["created_at"],
        }

    async def create_alert_channel(self, data: dict[str, Any]) -> dict[str, Any]:
        cur = await self.conn.execute(
            """
            INSERT INTO alert_channels (
                name, channel_type, target, enabled,
                notify_on_down, notify_on_recovery, notify_on_degraded, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                data["channel_type"],
                data["target"],
                int(data.get("enabled", True)),
                int(data.get("notify_on_down", True)),
                int(data.get("notify_on_recovery", True)),
                int(data.get("notify_on_degraded", False)),
                utc_iso(),
            ),
        )
        await self.conn.commit()
        row_cur = await self.conn.execute("SELECT * FROM alert_channels WHERE id = ?", (cur.lastrowid,))
        row = await row_cur.fetchone()
        assert row is not None
        return self._row_to_channel(row)

    async def update_alert_channel(self, channel_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM alert_channels WHERE id = ?", (channel_id,))
        if not await cur.fetchone():
            return None
        updates: list[str] = []
        values: list[Any] = []
        for k in ("name", "channel_type", "target"):
            if k in patch and patch[k] is not None:
                updates.append(f"{k} = ?")
                values.append(patch[k])
        for bk in ("enabled", "notify_on_down", "notify_on_recovery", "notify_on_degraded"):
            if bk in patch and patch[bk] is not None:
                updates.append(f"{bk} = ?")
                values.append(int(bool(patch[bk])))
        if updates:
            values.append(channel_id)
            await self.conn.execute(f"UPDATE alert_channels SET {', '.join(updates)} WHERE id = ?", values)
            await self.conn.commit()
        row_cur = await self.conn.execute("SELECT * FROM alert_channels WHERE id = ?", (channel_id,))
        row = await row_cur.fetchone()
        return self._row_to_channel(row) if row else None

    async def delete_alert_channel(self, channel_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM alert_channels WHERE id = ?", (channel_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    async def record_alert_log(
        self,
        channel_id: int | None,
        monitor_id: int | None,
        incident_id: int | None,
        event_type: str,
        message: str,
        success: bool,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        now = utc_iso()
        cur = await self.conn.execute(
            """
            INSERT INTO alert_logs (
                channel_id, monitor_id, incident_id, event_type, message, success, error_message, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (channel_id, monitor_id, incident_id, event_type, message, int(success), error_message, now),
        )
        await self.conn.commit()
        return {
            "id": cur.lastrowid,
            "channel_id": channel_id,
            "monitor_id": monitor_id,
            "incident_id": incident_id,
            "event_type": event_type,
            "message": message,
            "success": success,
            "error_message": error_message,
            "sent_at": now,
        }

    async def list_alert_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """
            SELECT l.*, c.name AS channel_name, c.channel_type AS channel_type, m.name AS monitor_name
            FROM alert_logs l
            LEFT JOIN alert_channels c ON c.id = l.channel_id
            LEFT JOIN monitors m ON m.id = l.monitor_id
            ORDER BY l.id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["success"] = bool(item["success"])
            out.append(item)
        return out

    async def get_settings(self) -> dict[str, int]:
        cur = await self.conn.execute("SELECT key, value FROM app_settings")
        rows = await cur.fetchall()
        raw = {r["key"]: r["value"] for r in rows}
        return {
            "retention_days": int(raw.get("retention_days", DEFAULT_RETENTION_DAYS)),
            "ssl_warning_days": int(raw.get("ssl_warning_days", 14)),
        }

    async def update_settings(self, retention_days: int, ssl_warning_days: int) -> dict[str, int]:
        await self.conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
            ("retention_days", str(retention_days)),
        )
        await self.conn.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
            ("ssl_warning_days", str(ssl_warning_days)),
        )
        await self.conn.commit()
        return {"retention_days": retention_days, "ssl_warning_days": ssl_warning_days}

    async def prune_old_checks(self, retention_days: int) -> int:
        cutoff = utc_iso(utc_now() - timedelta(days=retention_days))
        cur = await self.conn.execute("DELETE FROM check_results WHERE checked_at < ?", (cutoff,))
        await self.conn.commit()
        return cur.rowcount

    async def get_dashboard_summary(self) -> dict[str, Any]:
        monitors = await self.list_monitors()
        settings = await self.get_settings()
        ssl_warn_days = settings["ssl_warning_days"]

        up_count = sum(1 for m in monitors if not m["is_paused"] and m["current_status"] == "up")
        degraded_count = sum(1 for m in monitors if not m["is_paused"] and m["current_status"] == "degraded")
        down_count = sum(1 for m in monitors if not m["is_paused"] and m["current_status"] == "down")
        paused_count = sum(1 for m in monitors if m["is_paused"])
        unknown_count = sum(1 for m in monitors if not m["is_paused"] and m["current_status"] == "unknown")

        uptimes = [m["uptime_24h"] for m in monitors if m["uptime_24h"] is not None]
        avg_uptime_24h = round(sum(uptimes) / len(uptimes), 2) if uptimes else None

        rts = [m["last_response_time_ms"] for m in monitors if m["last_response_time_ms"] is not None and not m["is_paused"]]
        avg_response_ms = round(sum(rts) / len(rts), 2) if rts else None

        expiring_ssl = sum(
            1
            for m in monitors
            if m["ssl_days_remaining"] is not None and m["ssl_days_remaining"] <= ssl_warn_days
        )

        inc_cur = await self.conn.execute("SELECT COUNT(*) AS cnt FROM incidents WHERE status = 'ongoing'")
        inc_row = await inc_cur.fetchone()
        active_incidents = inc_row["cnt"] if inc_row else 0

        return {
            "total_monitors": len(monitors),
            "up_count": up_count,
            "degraded_count": degraded_count,
            "down_count": down_count,
            "paused_count": paused_count,
            "unknown_count": unknown_count,
            "avg_uptime_24h": avg_uptime_24h,
            "avg_response_ms": avg_response_ms,
            "active_incidents": active_incidents,
            "expiring_ssl_count": expiring_ssl,
            "settings": settings,
        }
