@echo off
setlocal
cd /d "%~dp0"

echo Starting PulseWatch Website Uptime ^& Performance Monitor...
echo Dashboard:   http://127.0.0.1:8000
echo Status Page: http://127.0.0.1:8000/status
echo Press Ctrl+C to stop the server.
echo.

REM Wait in background until port 8000 is ready, then open the browser
start "" /b powershell -NoProfile -Command "for ($i=0; $i -lt 30; $i++) { Start-Sleep -Milliseconds 500; try { Invoke-WebRequest 'http://127.0.0.1:8000/api/health' -UseBasicParsing -TimeoutSec 2 | Out-Null; Start-Process 'http://127.0.0.1:8000'; break } catch {} }"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
) else (
    uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
)

if errorlevel 1 (
    echo.
    echo Server exited with an error. Press any key to close...
    pause >nul
)
