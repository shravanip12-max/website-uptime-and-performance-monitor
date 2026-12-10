"""End-to-end API, incident lifecycle, export, and WebSocket tests."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


class _ToggleState:
    healthy = True


class _ControllableHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if _ToggleState.healthy:
            body = b"ALL_OK"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = b"DOWN"
            self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def controllable_url() -> str:
    _ToggleState.healthy = True
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ControllableHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_monitor.db"
    monkeypatch.setenv("MONITOR_DB_PATH", str(db_file))
    with TestClient(app) as tc:
        # Disable default desktop toast during automated tests
        channels = tc.get("/api/alerts/channels").json()
        for ch in channels:
            tc.patch(f"/api/alerts/channels/{ch['id']}", json={"enabled": False})
        yield tc


def test_health_and_summary(client: TestClient) -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    s = client.get("/api/summary")
    assert s.status_code == 200
    assert s.json()["total_monitors"] == 0

    for path in ("/", "/status", "/dashboard/app.js", "/dashboard/styles.css"):
        page = client.get(path)
        assert page.status_code == 200


def test_monitor_crud_incident_lifecycle_and_exports(client: TestClient, controllable_url: str) -> None:
    # Create paused monitor so background loop doesn't race with manual checks
    create_res = client.post(
        "/api/monitors",
        json={
            "name": "Local Service",
            "url": controllable_url,
            "interval_seconds": 60,
            "expected_status": 200,
            "keyword": "ALL_OK",
            "is_paused": True,
            "tags": ["local", "test"],
        },
    )
    assert create_res.status_code == 201
    monitor = create_res.json()
    mid = monitor["id"]
    assert monitor["tags"] == ["local", "test"]

    # 1. Healthy check
    chk1 = client.post(f"/api/monitors/{mid}/check").json()
    assert chk1["check"]["status"] == "up"
    assert chk1["monitor"]["uptime_24h"] == 100.0

    # 2. Outage check -> creates ongoing incident
    _ToggleState.healthy = False
    chk2 = client.post(f"/api/monitors/{mid}/check").json()
    assert chk2["check"]["status"] == "down"

    ongoing = client.get(f"/api/incidents?monitor_id={mid}&status=ongoing").json()
    assert len(ongoing) == 1
    inc_id = ongoing[0]["id"]

    # Acknowledge incident
    ack = client.post(f"/api/incidents/{inc_id}/acknowledge").json()
    assert ack["acknowledged"] is True

    # 3. Recovery check -> resolves ongoing incident
    _ToggleState.healthy = True
    chk3 = client.post(f"/api/monitors/{mid}/check").json()
    assert chk3["check"]["status"] == "up"

    resolved = client.get(f"/api/incidents?monitor_id={mid}&status=resolved").json()
    assert len(resolved) == 1
    assert resolved[0]["duration_seconds"] >= 0

    # 4. Analytics & CSV export
    analytics = client.get(f"/api/monitors/{mid}/analytics").json()
    assert analytics["latency"]["sample_count"] == 2
    assert analytics["uptime"]["24h"] is not None

    csv_resp = client.get(f"/api/monitors/{mid}/export.csv")
    assert csv_resp.status_code == 200
    assert "checked_at,status,status_code" in csv_resp.text

    # 5. JSON export & import
    exported = client.get("/api/export/monitors").json()
    assert len(exported["monitors"]) == 1

    # 6. Pause toggle & delete
    toggled = client.post(f"/api/monitors/{mid}/pause").json()
    assert toggled["is_paused"] is False

    deleted = client.delete(f"/api/monitors/{mid}")
    assert deleted.status_code == 200
    assert client.get(f"/api/monitors/{mid}").status_code == 404


def test_alert_channels_and_settings(client: TestClient) -> None:
    created = client.post(
        "/api/alerts/channels",
        json={
            "name": "Local Hook",
            "channel_type": "webhook",
            "target": "http://127.0.0.1:9999/hook",
            "enabled": True,
        },
    )
    assert created.status_code == 201
    cid = created.json()["id"]

    listed = client.get("/api/alerts/channels").json()
    assert any(c["id"] == cid for c in listed)

    assert client.delete(f"/api/alerts/channels/{cid}").status_code == 200

    updated_set = client.put("/api/settings", json={"retention_days": 14, "ssl_warning_days": 7}).json()
    assert updated_set["retention_days"] == 14
    assert updated_set["ssl_warning_days"] == 7


def test_websocket_connection(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        assert ws is not None
