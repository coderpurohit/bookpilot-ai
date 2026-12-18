<#
  BookPilot AI - start the application on Windows 11.

      powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1

  Serves the built UI and the API at http://127.0.0.1:8000 and opens it in your browser.
  Keep this window open while you work; press Ctrl+C to stop.
  (Runs without auto-reload on purpose: the KDP browser automation needs the default
  Windows event loop, which reload mode replaces.)
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$VenvPy = Join-Path $Backend ".venv\Scripts\python.exe"

# Portable Java from setup (tools\jre) for EPUBCheck, when Java is not installed system-wide.
$BundledJre = Join-Path $Root "tools\jre\bin"
if (Test-Path (Join-Path $BundledJre "java.exe")) { $env:PATH = "$BundledJre;$env:PATH" }

# Chromium for the KDP window, kept in tools\ms-playwright. Installed here if it is missing.
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Root "tools\ms-playwright"
if ((Test-Path $VenvPy) -and -not (Get-ChildItem $env:PLAYWRIGHT_BROWSERS_PATH -Filter "chromium-*" -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName "chrome-win64\chrome.exe") })) {
    Write-Host "Installing Chromium for the KDP browser window (one time)..." -ForegroundColor Cyan
    & $VenvPy -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { Write-Host "Chromium install failed; BookPilot will use your installed Chrome or Edge." -ForegroundColor Yellow }
}

if (-not (Test-Path $VenvPy)) {
    Write-Host "Not set up yet. Run: powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1" -ForegroundColor Red
    exit 1
}
if (-not (Test-Path (Join-Path $Root "frontend\dist\index.html"))) {
    Write-Host "The UI is not built. Run setup.ps1 again (or: cd frontend; npm run build)." -ForegroundColor Red
    exit 1
}

# Start Ollama in the background if it is installed but not running (optional).
if (Get-Command "ollama" -ErrorAction SilentlyContinue) {
    try { Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -UseBasicParsing -TimeoutSec 2 | Out-Null }
    catch { Start-Process -WindowStyle Hidden -FilePath "ollama" -ArgumentList "serve" }
}

# An older BookPilot still running would keep serving old code: stop and say so.
$busy = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $ids = ($busy | Select-Object -ExpandProperty OwningProcess -Unique) -join ", "
    Write-Host "Port 8000 is already in use (process $ids) - probably an older BookPilot that is still running." -ForegroundColor Red
    Write-Host "Stop it with Ctrl+C in its window, or run:" -ForegroundColor Yellow
    Write-Host '  powershell -Command "Get-NetTCPConnection -LocalPort 8000 -State Listen | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }"'
    Write-Host "Then run this script again."
    exit 1
}

Write-Host "Starting BookPilot AI at http://127.0.0.1:8000 ..." -ForegroundColor Cyan
Start-Job -ScriptBlock { Start-Sleep -Seconds 4; Start-Process "http://127.0.0.1:8000/dashboard" } | Out-Null
Push-Location $Backend
try { & $VenvPy run.py } finally { Pop-Location }
