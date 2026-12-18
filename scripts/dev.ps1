<#
  BookPilot AI - development mode on Windows (UI hot reload).

      powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1

  Opens the API in a second PowerShell window (port 8000) and runs the Vite dev server
  here (http://localhost:5173, proxies /api and /ws to the API).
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
if (-not (Test-Path $VenvPy)) { Write-Host "Run scripts\setup.ps1 first." -ForegroundColor Red; exit 1 }

Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$Backend'; & '$VenvPy' run.py"
Push-Location (Join-Path $Root "frontend")
try { npm run dev } finally { Pop-Location }
