"""Tests for the async HTTP/HTTPS probe engine."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.prober import run_probe


class _ProbeTestHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/ok":
            body = b"service status: healthy"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/slow":
            time.sleep(0.22)
            body = b"slow response"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/err":
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b"unavailable")
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        payload = self.rfile.read(length)
        self.send_response(201)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture(scope="module")
def local_server_url() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeTestHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


async def test_probe_up_with_keyword_and_timings(local_server_url: str) -> None:
    res = await run_probe(
        {
            "id": 1,
            "url": f"{local_server_url}/ok",
            "method": "GET",
            "timeout_seconds": 5,
            "expected_status": 200,
            "degraded_threshold_ms": 2000,
            "keyword": "healthy",
        }
    )
    assert res["status"] == "up"
    assert res["status_code"] == 200
    assert res["response_time_ms"] >= 0
    assert res["dns_time_ms"] is not None
    assert res["connect_time_ms"] is not None
    assert res["ttfb_time_ms"] is not None
    assert res["error_message"] is None


async def test_probe_degraded_when_over_threshold(local_server_url: str) -> None:
    res = await run_probe(
        {
            "id": 2,
            "url": f"{local_server_url}/slow",
            "method": "GET",
            "timeout_seconds": 5,
            "expected_status": 200,
            "degraded_threshold_ms": 80,
        }
    )
    assert res["status"] == "degraded"
    assert res["status_code"] == 200
    assert res["response_time_ms"] >= 180


async def test_probe_down_on_unexpected_status_and_missing_keyword(local_server_url: str) -> None:
    res_status = await run_probe(
        {
            "id": 3,
            "url": f"{local_server_url}/err",
            "method": "GET",
            "timeout_seconds": 5,
            "expected_status": 200,
            "degraded_threshold_ms": 1500,
        }
    )
    assert res_status["status"] == "down"
    assert res_status["status_code"] == 503

    res_kw = await run_probe(
        {
            "id": 4,
            "url": f"{local_server_url}/ok",
            "method": "GET",
            "timeout_seconds": 5,
            "expected_status": 200,
            "degraded_threshold_ms": 1500,
            "keyword": "missing-token",
        }
    )
    assert res_kw["status"] == "down"
    assert "missing-token" in (res_kw["error_message"] or "")


async def test_probe_post_method(local_server_url: str) -> None:
    res = await run_probe(
        {
            "id": 5,
            "url": f"{local_server_url}/post",
            "method": "POST",
            "body": '{"ping":true}',
            "timeout_seconds": 5,
            "expected_status": 201,
            "degraded_threshold_ms": 1500,
            "keyword": "ping",
        }
    )
    assert res["status"] == "up"
    assert res["status_code"] == 201
