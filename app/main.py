"""FastAPI application entrypoint, REST API, WebSocket stream, and static pages."""

from __future__ import annotations

import asyncio
import csv
import io
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.config import AUTO_SEED_DEMO, DASHBOARD_DIR, get_db_path
from app.database import Database
from app.models import (
    AlertChannelCreate,
    AlertChannelUpdate,
    MonitorCreate,
    MonitorUpdate,
    SettingsUpdate,
)
from app.notifier import send_channel_notification
from app.scheduler import MonitorScheduler, WebSocketHub


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = Database(get_db_path())
    await db.connect()
    hub = WebSocketHub()
    scheduler = MonitorScheduler(db, hub)

    app.state.db = db
    app.state.hub = hub
    app.state.scheduler = scheduler

    if AUTO_SEED_DEMO and len(await db.list_monitors()) == 0:
        await _seed_demo_monitors(db, scheduler)

    scheduler.start()
    try:
        yield
    finally:
        await scheduler.stop()
        await db.close()


app = FastAPI(
    title="PulseWatch — Website Uptime & Performance Monitor",
    version=__version__,
    lifespan=lifespan,
)

if DASHBOARD_DIR.exists():
    app.mount("/dashboard", StaticFiles(directory=str(DASHBOARD_DIR)), name="dashboard")


def _db() -> Database:
    return app.state.db


def _scheduler() -> MonitorScheduler:
    return app.state.scheduler


def _hub() -> WebSocketHub:
    return app.state.hub


# ---------- Pages ----------


@app.get("/", include_in_schema=False)
async def serve_dashboard() -> FileResponse:
    return FileResponse(DASHBOARD_DIR / "index.html")


@app.get("/status", include_in_schema=False)
async def serve_status_page() -> FileResponse:
    return FileResponse(DASHBOARD_DIR / "status.html")


# ---------- Health & Summary ----------


@app.get("/api/health")
async def api_health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/api/summary")
async def api_summary() -> dict[str, Any]:
    return await _db().get_dashboard_summary()


# ---------- Monitors ----------


@app.get("/api/monitors")
async def api_list_monitors() -> list[dict[str, Any]]:
    return await _db().list_monitors()


@app.post("/api/monitors", status_code=201)
async def api_create_monitor(payload: MonitorCreate) -> dict[str, Any]:
    created = await _db().create_monitor(payload.model_dump())
    if not created["is_paused"]:
        asyncio.create_task(_scheduler().execute_monitor_check(created))
    await _hub().broadcast("monitors_changed", {"action": "created", "monitor_id": created["id"]})
    return created


@app.get("/api/monitors/{monitor_id}")
async def api_get_monitor(monitor_id: int) -> dict[str, Any]:
    monitor = await _db().get_monitor(monitor_id)
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor not found")
    return monitor


@app.patch("/api/monitors/{monitor_id}")
async def api_update_monitor(monitor_id: int, payload: MonitorUpdate) -> dict[str, Any]:
    patch = payload.model_dump(exclude_unset=True)
    updated = await _db().update_monitor(monitor_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="Monitor not found")
    await _hub().broadcast("monitors_changed", {"action": "updated", "monitor_id": monitor_id})
    return updated


@app.delete("/api/monitors/{monitor_id}")
async def api_delete_monitor(monitor_id: int) -> dict[str, Any]:
    deleted = await _db().delete_monitor(monitor_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Monitor not found")
    await _hub().broadcast("monitors_changed", {"action": "deleted", "monitor_id": monitor_id})
    return {"deleted": True, "id": monitor_id}


@app.post("/api/monitors/{monitor_id}/pause")
async def api_toggle_pause(monitor_id: int, paused: bool | None = Query(default=None)) -> dict[str, Any]:
    existing = await _db().get_monitor(monitor_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Monitor not found")
    next_state = (not existing["is_paused"]) if paused is None else paused
    updated = await _db().update_monitor(monitor_id, {"is_paused": next_state})
    await _hub().broadcast("monitors_changed", {"action": "paused", "monitor_id": monitor_id})
    assert updated is not None
    return updated


@app.post("/api/monitors/{monitor_id}/check")
async def api_check_monitor_now(monitor_id: int) -> dict[str, Any]:
    monitor = await _db().get_monitor(monitor_id)
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor not found")
    check = await _scheduler().execute_monitor_check(monitor)
    refreshed = await _db().get_monitor(monitor_id)
    return {"check": check, "monitor": refreshed}


@app.post("/api/monitors/check-all")
async def api_check_all_now() -> dict[str, Any]:
    results = await _scheduler().check_all_now()
    return {"checked": len(results)}


@app.get("/api/monitors/{monitor_id}/checks")
async def api_monitor_checks(
    monitor_id: int,
    limit: int = Query(default=100, ge=1, le=2000),
    hours: int | None = Query(default=None, ge=1, le=720),
) -> list[dict[str, Any]]:
    monitor = await _db().get_monitor(monitor_id)
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor not found")
    return await _db().get_monitor_checks(monitor_id, limit=limit, hours=hours)


@app.get("/api/monitors/{monitor_id}/analytics")
async def api_monitor_analytics(monitor_id: int) -> dict[str, Any]:
    monitor = await _db().get_monitor(monitor_id)
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor not found")
    return await _db().get_monitor_analytics(monitor_id)


@app.get("/api/monitors/{monitor_id}/export.csv")
async def api_export_monitor_csv(monitor_id: int, limit: int = Query(default=1000, ge=1, le=5000)) -> StreamingResponse:
    monitor = await _db().get_monitor(monitor_id)
    if not monitor:
        raise HTTPException(status_code=404, detail="Monitor not found")
    checks = await _db().get_monitor_checks(monitor_id, limit=limit)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "checked_at",
            "status",
            "status_code",
            "response_time_ms",
            "dns_time_ms",
            "connect_time_ms",
            "tls_time_ms",
            "ttfb_time_ms",
            "transfer_time_ms",
            "content_length",
            "ssl_days_remaining",
            "error_message",
        ]
    )
    for c in checks:
        writer.writerow(
            [
                c["checked_at"],
                c["status"],
                c["status_code"] or "",
                c["response_time_ms"],
                c["dns_time_ms"] if c["dns_time_ms"] is not None else "",
                c["connect_time_ms"] if c["connect_time_ms"] is not None else "",
                c["tls_time_ms"] if c["tls_time_ms"] is not None else "",
                c["ttfb_time_ms"] if c["ttfb_time_ms"] is not None else "",
                c["transfer_time_ms"] if c["transfer_time_ms"] is not None else "",
                c["content_length"] if c["content_length"] is not None else "",
                c["ssl_days_remaining"] if c["ssl_days_remaining"] is not None else "",
                c["error_message"] or "",
            ]
        )

    buf.seek(0)
    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in monitor["name"])
    headers = {"Content-Disposition": f'attachment; filename="{safe_name}_checks.csv"'}
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers=headers)


# ---------- Import / Export / Demo ----------


@app.get("/api/export/monitors")
async def api_export_monitors() -> Response:
    monitors = await _db().list_monitors()
    exported = [
        {
            "name": m["name"],
            "url": m["url"],
            "method": m["method"],
            "interval_seconds": m["interval_seconds"],
            "timeout_seconds": m["timeout_seconds"],
            "degraded_threshold_ms": m["degraded_threshold_ms"],
            "expected_status": m["expected_status"],
            "follow_redirects": m["follow_redirects"],
            "keyword": m["keyword"],
            "headers": m["headers"],
            "body": m["body"],
            "verify_ssl": m["verify_ssl"],
            "is_paused": m["is_paused"],
            "tags": m["tags"],
        }
        for m in monitors
    ]
    import json

    return Response(
        content=json.dumps({"monitors": exported}, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="pulsewatch_monitors.json"'},
    )


@app.post("/api/import/monitors")
async def api_import_monitors(payload: dict[str, Any]) -> dict[str, Any]:
    raw_list = payload.get("monitors")
    if not isinstance(raw_list, list):
        raise HTTPException(status_code=400, detail="Payload must include a 'monitors' array")
    created_ids: list[int] = []
    for item in raw_list:
        validated = MonitorCreate(**item)
        created = await _db().create_monitor(validated.model_dump())
        created_ids.append(created["id"])
        if not created["is_paused"]:
            asyncio.create_task(_scheduler().execute_monitor_check(created))
    await _hub().broadcast("monitors_changed", {"action": "imported", "count": len(created_ids)})
    return {"imported": len(created_ids), "ids": created_ids}


async def _seed_demo_monitors(db: Database, scheduler: MonitorScheduler) -> list[dict[str, Any]]:
    """Create starter sample monitors when requested or on cloud demo startup."""
    samples = [
        MonitorCreate(
            name="Google Search",
            url="https://www.google.com",
            interval_seconds=30,
            degraded_threshold_ms=1200,
            tags=["search", "prod"],
        ),
        MonitorCreate(
            name="GitHub API",
            url="https://api.github.com",
            interval_seconds=60,
            degraded_threshold_ms=1500,
            tags=["api", "dev"],
        ),
        MonitorCreate(
            name="Cloudflare DNS",
            url="https://1.1.1.1",
            interval_seconds=30,
            degraded_threshold_ms=800,
            expected_status=0,
            tags=["infra", "dns"],
        ),
        MonitorCreate(
            name="Example Web",
            url="https://example.com",
            interval_seconds=60,
            keyword="Example Domain",
            tags=["web"],
        ),
    ]
    existing_urls = {m["url"] for m in await db.list_monitors()}
    created: list[dict[str, Any]] = []
    for s in samples:
        if s.url not in existing_urls:
            m = await db.create_monitor(s.model_dump())
            created.append(m)
            asyncio.create_task(scheduler.execute_monitor_check(m))
    return created


@app.post("/api/demo/seed")
async def api_seed_demo_monitors() -> dict[str, Any]:
    created = await _seed_demo_monitors(_db(), _scheduler())
    await _hub().broadcast("monitors_changed", {"action": "seeded", "count": len(created)})
    return {"created": len(created)}


# ---------- Incidents ----------


@app.get("/api/incidents")
async def api_list_incidents(
    monitor_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return await _db().list_incidents(monitor_id=monitor_id, status=status, limit=limit)


@app.post("/api/incidents/{incident_id}/acknowledge")
async def api_acknowledge_incident(incident_id: int) -> dict[str, Any]:
    inc = await _db().acknowledge_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found")
    await _hub().broadcast("incident_updated", inc)
    return inc


# ---------- Alerts ----------


@app.get("/api/alerts/channels")
async def api_list_alert_channels() -> list[dict[str, Any]]:
    return await _db().list_alert_channels()


@app.post("/api/alerts/channels", status_code=201)
async def api_create_alert_channel(payload: AlertChannelCreate) -> dict[str, Any]:
    return await _db().create_alert_channel(payload.model_dump())


@app.patch("/api/alerts/channels/{channel_id}")
async def api_update_alert_channel(channel_id: int, payload: AlertChannelUpdate) -> dict[str, Any]:
    updated = await _db().update_alert_channel(channel_id, payload.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Alert channel not found")
    return updated


@app.delete("/api/alerts/channels/{channel_id}")
async def api_delete_alert_channel(channel_id: int) -> dict[str, Any]:
    deleted = await _db().delete_alert_channel(channel_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Alert channel not found")
    return {"deleted": True, "id": channel_id}


@app.post("/api/alerts/channels/{channel_id}/test")
async def api_test_alert_channel(channel_id: int) -> dict[str, Any]:
    channels = await _db().list_alert_channels()
    channel = next((c for c in channels if c["id"] == channel_id), None)
    if not channel:
        raise HTTPException(status_code=404, detail="Alert channel not found")
    ok, err = await send_channel_notification(
        channel=channel,
        event_type="test",
        title="PulseWatch Test Notification",
        message="This is a test alert from your local Website Uptime & Performance Monitor.",
        payload={"test": True},
    )
    log = await _db().record_alert_log(
        channel_id=channel_id,
        monitor_id=None,
        incident_id=None,
        event_type="test",
        message="Test notification sent",
        success=ok,
        error_message=err,
    )
    return {"success": ok, "error": err, "log": log}


@app.get("/api/alerts/logs")
async def api_list_alert_logs(limit: int = Query(default=100, ge=1, le=500)) -> list[dict[str, Any]]:
    return await _db().list_alert_logs(limit=limit)


# ---------- Settings & Maintenance ----------


@app.get("/api/settings")
async def api_get_settings() -> dict[str, int]:
    return await _db().get_settings()


@app.put("/api/settings")
async def api_update_settings(payload: SettingsUpdate) -> dict[str, int]:
    return await _db().update_settings(payload.retention_days, payload.ssl_warning_days)


@app.post("/api/maintenance/prune")
async def api_prune_checks() -> dict[str, int]:
    settings = await _db().get_settings()
    deleted = await _db().prune_old_checks(settings["retention_days"])
    return {"deleted": deleted}


# ---------- WebSocket ----------


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    hub = _hub()
    await hub.connect(ws)
    try:
        while True:
            # Keep connection alive; ignore client pings or echo
            await ws.receive_text()
    except WebSocketDisconnect:
        await hub.disconnect(ws)
    except Exception:
        await hub.disconnect(ws)
