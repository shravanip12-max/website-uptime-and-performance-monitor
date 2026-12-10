"""Background monitoring scheduler, incident manager, and WebSocket hub."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket

from app.config import MAX_CONCURRENT_CHECKS
from app.database import Database
from app.notifier import dispatch_alerts
from app.prober import run_probe


class WebSocketHub:
    """Manages active WebSocket clients for live dashboard updates."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def broadcast(self, event_type: str, data: Any) -> None:
        payload = json.dumps({"type": event_type, "data": data, "timestamp": datetime.now(timezone.utc).isoformat()})
        async with self._lock:
            clients = list(self._clients)
        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_text(payload)
            except Exception:
                stale.append(ws)
        if stale:
            async with self._lock:
                for ws in stale:
                    self._clients.discard(ws)


class MonitorScheduler:
    """Periodic async probe scheduler with incident state transitions."""

    def __init__(self, db: Database, hub: WebSocketHub) -> None:
        self.db = db
        self.hub = hub
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_CHECKS)
        self._in_flight: set[int] = set()
        self._last_scheduled: dict[int, float] = {}
        self._last_prune: float = 0.0
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="monitor-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                now = time.monotonic()
                monitors = await self.db.list_active_monitors_raw()
                for m in monitors:
                    mid = m["id"]
                    if mid in self._in_flight:
                        continue
                    last = self._last_scheduled.get(mid, 0.0)
                    interval = float(m["interval_seconds"])
                    if now - last >= interval:
                        self._last_scheduled[mid] = now
                        asyncio.create_task(self.execute_monitor_check(m))

                # Prune old checks once per hour
                if now - self._last_prune >= 3600.0:
                    self._last_prune = now
                    settings = await self.db.get_settings()
                    await self.db.prune_old_checks(settings["retention_days"])

            except asyncio.CancelledError:
                raise
            except Exception:
                pass

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

    async def execute_monitor_check(self, monitor: dict[str, Any]) -> dict[str, Any]:
        """Run a probe, store result, update incidents/alerts, and broadcast live update."""
        mid = monitor["id"]
        self._in_flight.add(mid)
        try:
            async with self._semaphore:
                prev_status = await self.db.get_previous_check_status(mid)
                probe_res = await run_probe(monitor)
                saved_check = await self.db.record_check(probe_res)
                self._last_scheduled[mid] = time.monotonic()

                new_status = saved_check["status"]
                incident_event: dict[str, Any] | None = None

                if new_status == "down":
                    open_inc = await self.db.get_open_incident(mid)
                    if open_inc is None:
                        cause = saved_check.get("error_message") or "Target unreachable"
                        created_inc = await self.db.create_incident(mid, cause)
                        incident_event = created_inc
                        await dispatch_alerts(
                            self.db,
                            monitor,
                            "down",
                            created_inc,
                            f"{monitor['url']} is DOWN — {cause}",
                        )
                elif new_status in ("up", "degraded"):
                    open_inc = await self.db.get_open_incident(mid)
                    if open_inc is not None:
                        resolved_inc = await self.db.resolve_open_incident(mid)
                        incident_event = resolved_inc
                        dur = resolved_inc["duration_seconds"] if resolved_inc else 0
                        await dispatch_alerts(
                            self.db,
                            monitor,
                            "recovery",
                            resolved_inc,
                            f"{monitor['url']} recovered after {dur:.1f}s (status {saved_check.get('status_code')})",
                        )
                    elif new_status == "degraded" and prev_status != "degraded":
                        await dispatch_alerts(
                            self.db,
                            monitor,
                            "degraded",
                            None,
                            f"{monitor['url']} is DEGRADED ({saved_check['response_time_ms']:.0f}ms)",
                        )

                enriched_monitor = await self.db.get_monitor(mid)
                summary = await self.db.get_dashboard_summary()

                await self.hub.broadcast(
                    "check_completed",
                    {
                        "monitor": enriched_monitor,
                        "check": saved_check,
                        "incident": incident_event,
                        "summary": summary,
                    },
                )
                return saved_check
        finally:
            self._in_flight.discard(mid)

    async def check_all_now(self) -> list[dict[str, Any]]:
        monitors = await self.db.list_active_monitors_raw()
        if not monitors:
            return []
        tasks = [self.execute_monitor_check(m) for m in monitors]
        return await asyncio.gather(*tasks)
