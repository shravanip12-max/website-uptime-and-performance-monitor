# PulseWatch — Local Website Uptime & Performance Monitoring System

A self-contained, local-first website and API uptime & performance monitoring suite built to run right on your Windows laptop with **zero external databases or cloud dependencies**.

> **Dashboard:** `http://127.0.0.1:8000` · **Status Page:** `http://127.0.0.1:8000/status`

## Features

- **Real-Time Mission Control Dashboard (`/`)** — Live WebSocket-powered status updates, KPI overview, search & status filters, and 30-slot interactive uptime history strips.
- **Performance Phase Breakdown** — Measures **DNS Lookup**, **TCP Connect**, **TLS Handshake**, **TTFB (Time to First Byte)**, **Content Transfer**, and **Total Response Time (ms)** alongside **P50 / P95 / P99** latency percentiles and **24h / 7d / 30d** uptime SLAs.
- **SSL/TLS Certificate Inspector** — Tracks certificate issuer, subject, expiration date, and days remaining with early expiry warnings.
- **Automatic Incident Detection & Recovery** — Opens an incident on downtime, calculates exact outage duration upon recovery, supports acknowledgment, and maintains a full timeline.
- **Alerts & Notifications** — Built-in **Windows Desktop Toast notifications** plus **Webhook**, **Discord**, and **Slack** integrations with test triggers and delivery history logs.
- **Public Status Page (`/status`)** — Clean status overview page suitable for sharing or wall-displaying service health.
- **Import / Export & Reporting** — Download per-monitor **CSV check reports**, export/import monitor configurations as **JSON**, and configure automatic check history retention.

## Quick Start

### Option 1: Double-click `start.bat`
Simply double-click **`start.bat`** inside `C:\Users\shrav\Downloads\website uptime monitor`. It starts the local server and opens `http://127.0.0.1:8000` in your browser.

### Option 2: Run from PowerShell
```powershell
cd "C:\Users\shrav\Downloads\website uptime monitor"
.\start.ps1
```

Or directly via `uv`:
```powershell
cd "C:\Users\shrav\Downloads\website uptime monitor"
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Running Tests

```powershell
cd "C:\Users\shrav\Downloads\website uptime monitor"
uv run pytest -v
```

## Project Structure

```text
website uptime monitor/
├── app/
│   ├── config.py        # Paths & environment configuration
│   ├── database.py      # Async SQLite (WAL mode) storage & analytics
│   ├── main.py          # FastAPI REST API, CSV/JSON export & WebSocket server
│   ├── models.py        # Pydantic validation schemas
│   ├── notifier.py      # Windows Desktop Toast & Webhook/Discord/Slack dispatcher
│   ├── prober.py        # HTTP/HTTPS probe engine with phase timings & SSL inspector
│   └── scheduler.py     # Concurrent background monitor loop & incident state machine
├── dashboard/
│   ├── index.html       # Dashboard SPA
│   ├── status.html      # Public Status Page
│   ├── styles.css       # Dark-mode observability UI styles
│   ├── app.js           # Dashboard client, WebSocket handler & SVG charts
│   └── status.js        # Public status page client
├── tests/
│   ├── test_api.py      # End-to-end API, incident lifecycle & WebSocket tests
│   └── test_prober.py   # Probe engine & timing breakdown tests
├── data/                # Auto-created SQLite database (`monitor.db`)
├── pyproject.toml       # Project dependencies & pytest config
├── start.bat            # One-click Windows launcher
└── start.ps1            # PowerShell launcher
```

## Configuration (Optional Environment Variables)

| Variable | Default | Description |
| --- | --- | --- |
| `MONITOR_HOST` | `127.0.0.1` | Bind address |
| `MONITOR_PORT` | `8000` | HTTP server port |
| `MONITOR_DB_PATH` | `data/monitor.db` | SQLite database file path |
| `MONITOR_RETENTION_DAYS` | `30` | Default check log retention period |
| `MONITOR_MAX_CONCURRENT` | `15` | Max concurrent background probes |
| `AUTO_SEED_DEMO` | `0` | Set to `1` to auto-load sample monitors on empty startup |

## Deploy to Render (Permanent 24/7 Link)

This repository includes `render.yaml`, `requirements.txt`, and `.python-version` for one-click cloud deployment on [Render](https://render.com):

1. Sign in to **https://render.com** with your GitHub account.
2. Click **New +** → **Blueprint** (or **Web Service**) and select `shravanip12-max/website-uptime-and-performance-monitor`.
3. Render automatically reads `render.yaml` (`buildCommand: pip install -r requirements.txt`, `startCommand: uvicorn app.main:app --host 0.0.0.0 --port $PORT`, `AUTO_SEED_DEMO=1`) and gives you a permanent `https://...onrender.com` link.
