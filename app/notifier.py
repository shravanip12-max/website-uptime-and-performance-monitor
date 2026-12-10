"""Alert dispatching for Windows Desktop Toast notifications and HTTP Webhooks."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import httpx

from app.database import Database


def _escape_ps(text: str) -> str:
    return text.replace("'", "''").replace("\n", " ").replace("\r", " ")


def _send_windows_toast_sync(title: str, body: str) -> tuple[bool, str | None]:
    """Show a native Windows toast notification via PowerShell WinRT."""
    if sys.platform != "win32":
        return False, "Windows desktop toast is only supported on Windows"

    safe_title = _escape_ps(title[:100])
    safe_body = _escape_ps(body[:240])
    ps_script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>{safe_title}</text><text>{safe_body}</text></binding></visual></toast>')
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('PulseWatch Monitor').Show($toast)
"""
    import subprocess

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0:
            return True, None
        return False, proc.stderr.strip() or f"PowerShell exited with {proc.returncode}"
    except Exception as exc:
        return False, str(exc)


async def send_channel_notification(
    channel: dict[str, Any],
    event_type: str,
    title: str,
    message: str,
    payload: dict[str, Any],
) -> tuple[bool, str | None]:
    """Dispatch a single notification through the specified channel."""
    ctype = channel["channel_type"]
    target = channel["target"]

    if ctype == "desktop":
        return await asyncio.to_thread(_send_windows_toast_sync, title, message)

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(8.0)) as client:
            if ctype == "discord":
                body = {"content": f"**{title}**\n{message}"}
            elif ctype == "slack":
                body = {"text": f"*{title}*\n{message}"}
            else:
                body = {
                    "event": event_type,
                    "title": title,
                    "message": message,
                    "details": payload,
                }
            resp = await client.post(target, json=body)
            if 200 <= resp.status_code < 300:
                return True, None
            return False, f"HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        return False, str(exc)


async def dispatch_alerts(
    db: Database,
    monitor: dict[str, Any],
    event_type: str,
    incident: dict[str, Any] | None,
    message: str,
) -> list[dict[str, Any]]:
    """Send notifications to all matching enabled alert channels and record logs."""
    channels = await db.list_alert_channels()
    logs: list[dict[str, Any]] = []

    title_map = {
        "down": f"DOWN: {monitor['name']}",
        "recovery": f"RECOVERED: {monitor['name']}",
        "degraded": f"DEGRADED: {monitor['name']}",
        "test": f"TEST ALERT: {monitor['name']}",
    }
    title = title_map.get(event_type, f"ALERT: {monitor['name']}")

    for ch in channels:
        if not ch["enabled"]:
            continue
        if event_type == "down" and not ch["notify_on_down"]:
            continue
        if event_type == "recovery" and not ch["notify_on_recovery"]:
            continue
        if event_type == "degraded" and not ch["notify_on_degraded"]:
            continue

        ok, err = await send_channel_notification(
            channel=ch,
            event_type=event_type,
            title=title,
            message=message,
            payload={
                "monitor_id": monitor["id"],
                "monitor_name": monitor["name"],
                "url": monitor["url"],
                "incident_id": incident["id"] if incident else None,
            },
        )
        log = await db.record_alert_log(
            channel_id=ch["id"],
            monitor_id=monitor["id"],
            incident_id=incident["id"] if incident else None,
            event_type=event_type,
            message=f"{title} — {message}",
            success=ok,
            error_message=err,
        )
        logs.append(log)
    return logs
