"""Async website & API probe engine with phase timing and SSL inspection."""

from __future__ import annotations

import asyncio
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import USER_AGENT

_VERIFIED_SSL_CTX: ssl.SSLContext | None = None


def _get_ssl_context(verify_ssl: bool) -> ssl.SSLContext | bool:
    global _VERIFIED_SSL_CTX
    if not verify_ssl:
        return False
    if _VERIFIED_SSL_CTX is None:
        _VERIFIED_SSL_CTX = ssl.create_default_context()
    return _VERIFIED_SSL_CTX


def _parse_cert_name(rdns: tuple[Any, ...] | None) -> str | None:
    if not rdns:
        return None
    parts: list[str] = []
    for rdn in rdns:
        for key, val in rdn:
            if key in ("commonName", "organizationName"):
                parts.append(f"{val}")
    return ", ".join(parts) if parts else None


def _inspect_ssl_sync(hostname: str, port: int, timeout: float) -> dict[str, Any]:
    """Fetch TLS certificate metadata synchronously (executed in worker thread)."""
    ctx = ssl.create_default_context()
    with socket.create_connection((hostname, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
            cert = ssock.getpeercert()
            if not cert:
                return {}
            not_after_raw = cert.get("notAfter")
            expires_at_iso = None
            days_remaining = None
            if not_after_raw:
                dt = datetime.strptime(not_after_raw, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                expires_at_iso = dt.isoformat()
                days_remaining = int((dt - datetime.now(timezone.utc)).total_seconds() // 86400)
            return {
                "ssl_issuer": _parse_cert_name(cert.get("issuer")),
                "ssl_subject": _parse_cert_name(cert.get("subject")),
                "ssl_expires_at": expires_at_iso,
                "ssl_days_remaining": days_remaining,
            }


async def run_probe(monitor: dict[str, Any]) -> dict[str, Any]:
    """Execute a full uptime & performance probe for a single monitor."""
    url: str = monitor["url"]
    method: str = monitor.get("method", "GET")
    timeout_s: float = float(monitor.get("timeout_seconds", 10))
    expected_status: int = int(monitor.get("expected_status", 200))
    degraded_ms: float = float(monitor.get("degraded_threshold_ms", 1500))
    follow_redirects: bool = bool(monitor.get("follow_redirects", True))
    verify_ssl: bool = bool(monitor.get("verify_ssl", True))
    keyword: str | None = monitor.get("keyword")
    custom_headers: dict[str, str] = dict(monitor.get("headers") or {})
    body: str | None = monitor.get("body")

    checked_at = datetime.now(timezone.utc).isoformat()
    parsed = urlparse(url)
    hostname = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    base_result: dict[str, Any] = {
        "monitor_id": monitor["id"],
        "checked_at": checked_at,
        "status": "down",
        "status_code": None,
        "response_time_ms": 0.0,
        "dns_time_ms": None,
        "connect_time_ms": None,
        "tls_time_ms": None,
        "ttfb_time_ms": None,
        "transfer_time_ms": None,
        "content_length": None,
        "error_message": None,
        "ssl_days_remaining": None,
        "ssl_issuer": None,
        "ssl_subject": None,
        "ssl_expires_at": None,
        "redirect_count": 0,
        "final_url": url,
    }

    if not hostname:
        base_result["error_message"] = "Invalid URL hostname"
        return base_result

    overall_start = time.perf_counter()

    # 1. Measure DNS lookup explicitly
    dns_start = time.perf_counter()
    try:
        loop = asyncio.get_running_loop()
        await asyncio.wait_for(
            loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM),
            timeout=timeout_s,
        )
        dns_ms = round((time.perf_counter() - dns_start) * 1000.0, 2)
        base_result["dns_time_ms"] = dns_ms
    except Exception as exc:
        base_result["dns_time_ms"] = round((time.perf_counter() - dns_start) * 1000.0, 2)
        base_result["response_time_ms"] = round((time.perf_counter() - overall_start) * 1000.0, 2)
        base_result["error_message"] = f"DNS error: {exc}"
        return base_result

    # 2. HTTP(S) request with httpcore trace hooks for TCP / TLS / TTFB / Transfer breakdown
    timings: dict[str, float] = {}

    async def trace_hook(event_name: str, info: dict[str, Any]) -> None:
        now = time.perf_counter()
        if event_name == "connection.connect_tcp.started":
            timings.setdefault("tcp_start", now)
        elif event_name == "connection.connect_tcp.complete":
            if "tcp_start" in timings:
                timings["connect_ms"] = (now - timings["tcp_start"]) * 1000.0
        elif event_name == "connection.start_tls.started":
            timings.setdefault("tls_start", now)
        elif event_name == "connection.start_tls.complete":
            if "tls_start" in timings:
                timings["tls_ms"] = (now - timings["tls_start"]) * 1000.0
        elif event_name in ("http11.send_request_headers.started", "http2.send_request_headers.started"):
            timings["req_start"] = now
        elif event_name in ("http11.receive_response_headers.complete", "http2.receive_response_headers.complete"):
            timings["headers_end"] = now
            if "req_start" in timings:
                timings["ttfb_ms"] = (now - timings["req_start"]) * 1000.0
        elif event_name in ("http11.receive_response_body.complete", "http2.receive_response_body.complete"):
            if "headers_end" in timings:
                timings["transfer_ms"] = (now - timings["headers_end"]) * 1000.0

    headers = {"User-Agent": USER_AGENT, **custom_headers}
    limits = httpx.Limits(max_keepalive_connections=0, max_connections=5)
    ssl_verify = _get_ssl_context(verify_ssl)

    try:
        async with httpx.AsyncClient(
            verify=ssl_verify,
            follow_redirects=follow_redirects,
            timeout=httpx.Timeout(timeout_s),
            limits=limits,
        ) as client:
            req_kwargs: dict[str, Any] = {
                "method": method,
                "url": url,
                "headers": headers,
                "extensions": {"trace": trace_hook},
            }
            if method == "POST" and body is not None:
                req_kwargs["content"] = body.encode("utf-8")

            http_start = time.perf_counter()
            resp = await client.request(**req_kwargs)
            http_elapsed_ms = (time.perf_counter() - http_start) * 1000.0
            total_ms = round(dns_ms + http_elapsed_ms, 2)

            base_result["status_code"] = resp.status_code
            base_result["response_time_ms"] = total_ms
            base_result["connect_time_ms"] = round(timings["connect_ms"], 2) if "connect_ms" in timings else None
            base_result["tls_time_ms"] = round(timings["tls_ms"], 2) if "tls_ms" in timings else None
            base_result["ttfb_time_ms"] = round(timings["ttfb_ms"], 2) if "ttfb_ms" in timings else None
            base_result["transfer_time_ms"] = round(timings["transfer_ms"], 2) if "transfer_ms" in timings else None
            base_result["content_length"] = len(resp.content)
            base_result["redirect_count"] = len(resp.history)
            base_result["final_url"] = str(resp.url)

            # Evaluate HTTP status code
            status_ok = (
                (200 <= resp.status_code < 400)
                if expected_status == 0
                else (resp.status_code == expected_status)
            )
            if not status_ok:
                base_result["status"] = "down"
                base_result["error_message"] = (
                    f"Unexpected HTTP status {resp.status_code} (expected {expected_status or '2xx/3xx'})"
                )
            elif keyword and keyword.strip():
                body_text = resp.text
                if keyword not in body_text:
                    base_result["status"] = "down"
                    base_result["error_message"] = f"Keyword '{keyword}' not found in response body"
                elif total_ms > degraded_ms:
                    base_result["status"] = "degraded"
                    base_result["error_message"] = f"Slow response ({total_ms:.0f}ms > {degraded_ms:.0f}ms threshold)"
                else:
                    base_result["status"] = "up"
            elif total_ms > degraded_ms:
                base_result["status"] = "degraded"
                base_result["error_message"] = f"Slow response ({total_ms:.0f}ms > {degraded_ms:.0f}ms threshold)"
            else:
                base_result["status"] = "up"

    except httpx.TimeoutException:
        base_result["response_time_ms"] = round((time.perf_counter() - overall_start) * 1000.0, 2)
        base_result["status"] = "down"
        base_result["error_message"] = f"Request timed out after {timeout_s:.0f}s"
    except httpx.ConnectError as exc:
        base_result["response_time_ms"] = round((time.perf_counter() - overall_start) * 1000.0, 2)
        base_result["status"] = "down"
        base_result["error_message"] = f"Connection failed: {exc}"
    except Exception as exc:
        base_result["response_time_ms"] = round((time.perf_counter() - overall_start) * 1000.0, 2)
        base_result["status"] = "down"
        base_result["error_message"] = f"{type(exc).__name__}: {exc}"

    # 3. Inspect SSL certificate metadata for HTTPS endpoints
    if parsed.scheme == "https" and verify_ssl:
        try:
            ssl_meta = await asyncio.to_thread(_inspect_ssl_sync, hostname, port, min(timeout_s, 5.0))
            base_result.update(ssl_meta)
        except Exception:
            pass

    return base_result
