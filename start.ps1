$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "Starting PulseWatch Website Uptime & Performance Monitor..." -ForegroundColor Cyan
Write-Host "Dashboard:   http://127.0.0.1:8000" -ForegroundColor Green
Write-Host "Status Page: http://127.0.0.1:8000/status" -ForegroundColor Green
Write-Host "Press Ctrl+C to stop." -ForegroundColor Yellow

Start-Job -ScriptBlock {
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        try {
            Invoke-WebRequest "http://127.0.0.1:8000/api/health" -UseBasicParsing -TimeoutSec 2 | Out-Null
            Start-Process "http://127.0.0.1:8000"
            break
        } catch {}
    }
} | Out-Null

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path $venvPy) {
    & $venvPy -m uvicorn app.main:app --host 127.0.0.1 --port 8000
} else {
    uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
}
