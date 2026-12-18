<#
  BookPilot AI - make the Vercel website work, using this PC as the backend.

      powershell -ExecutionPolicy Bypass -File .\scripts\go-live.ps1

  Runs a separate, password-protected BookPilot (port 8001, data in data\live), opens a Cloudflare
  tunnel to it and redeploys the website with the tunnel's address. Your normal BookPilot and its
  books are not touched. Keep this window open; close it or press Ctrl+C to go offline.
  See docs\DEPLOY.md.
#>
param([string]$Site = "https://bookpilot-ai-mu.vercel.app", [int]$Port = 8001)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$VenvPy = Join-Path $Backend ".venv\Scripts\python.exe"
$EnvFile = Join-Path $Root ".env"
$LiveData = Join-Path $Root "data\live"
$TunnelLog = Join-Path $LiveData "tunnel.log"
$Local = "http://127.0.0.1:$Port"

function Stop-WithMessage([string]$Text) { Write-Host $Text -ForegroundColor Red; exit 1 }
function Get-Status([string]$Url) {
    # HTTP status of a GET; 0 when nothing answers.
    $code = & curl.exe -s -o NUL -m 15 -w "%{http_code}" $Url
    return [int]$code
}

if (-not (Test-Path $VenvPy)) { Stop-WithMessage "Not set up yet. Run scripts\setup.ps1 first." }
if (-not (Test-Path (Join-Path $Root "frontend\.vercel\project.json"))) {
    Stop-WithMessage "The website is not linked to Vercel. In the frontend folder run: npx vercel login, then: npx vercel link"
}
$Cloudflared = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $Cloudflared) {
    $Cloudflared = @("$env:ProgramFiles\cloudflared\cloudflared.exe", "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe",
                     (Join-Path $Root "tools\cloudflared.exe")) | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Cloudflared) { Stop-WithMessage "cloudflared is missing. Install it: winget install Cloudflare.cloudflared" }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    Stop-WithMessage "Port $Port is in use: BookPilot is probably already live in another window. Close that window first."
}
New-Item -ItemType Directory -Force $LiveData | Out-Null

# The password: created once, kept only in .env.
$Password = $null
if (Test-Path $EnvFile) {
    $line = Get-Content $EnvFile | Where-Object { $_ -match '^\s*BOOKPILOT_LIVE_PASSWORD\s*=' } | Select-Object -Last 1
    if ($line) { $Password = ($line -split '=', 2)[1].Trim().Trim('"') }
}
if (-not $Password) {
    $Password = (& $VenvPy -c "import secrets; print(secrets.token_urlsafe(15))").Trim()
    $old = if (Test-Path $EnvFile) { [IO.File]::ReadAllText($EnvFile).TrimEnd() + "`r`n" } else { "" }
    [IO.File]::WriteAllText($EnvFile, $old + "# Password for the public website (scripts\go-live.ps1)`r`nBOOKPILOT_LIVE_PASSWORD=$Password`r`n")
    Write-Host "Created a password for the website. It is in .env as BOOKPILOT_LIVE_PASSWORD."
}
if ($Password.Length -lt 12) { Stop-WithMessage "BOOKPILOT_LIVE_PASSWORD in .env is too short: use at least 12 characters." }

if (Get-Command "ollama" -ErrorAction SilentlyContinue) {
    try { Invoke-WebRequest -Uri "http://127.0.0.1:11434/api/tags" -UseBasicParsing -TimeoutSec 3 | Out-Null }
    catch { Start-Process -WindowStyle Hidden -FilePath "ollama" -ArgumentList "serve" }
}

$server = $null; $tunnel = $null
try {
    Write-Host "1/4 Starting the live BookPilot on port $Port ..." -ForegroundColor Cyan
    $env:BOOKPILOT_PASSWORD = $Password
    $env:BOOKPILOT_PORT = "$Port"
    $env:BOOKPILOT_HOST = "127.0.0.1"
    $env:BOOKPILOT_DATA_DIR = $LiveData
    $env:BOOKPILOT_CORS_ORIGINS = $Site
    $server = Start-Process -FilePath $VenvPy -ArgumentList "run.py" -WorkingDirectory $Backend -NoNewWindow -PassThru `
        -RedirectStandardOutput (Join-Path $LiveData "server.out.log") -RedirectStandardError (Join-Path $LiveData "server.err.log")
    foreach ($name in "PASSWORD", "PORT", "HOST", "DATA_DIR", "CORS_ORIGINS") { Remove-Item "Env:BOOKPILOT_$name" }
    for ($i = 0; $i -lt 60 -and (Get-Status "$Local/api/auth/status") -ne 200; $i++) { Start-Sleep -Milliseconds 500 }
    if ((Get-Status "$Local/api/projects") -ne 401) { throw "BookPilot did not start with its password. See data\live\server.err.log." }

    Write-Host "2/4 Opening the tunnel ..." -ForegroundColor Cyan
    if (Test-Path $TunnelLog) { Remove-Item $TunnelLog }
    # The rewritten Host header keeps BookPilot's own check for unknown host names in place.
    $tunnel = Start-Process -FilePath $Cloudflared -NoNewWindow -PassThru -RedirectStandardError $TunnelLog `
        -RedirectStandardOutput (Join-Path $LiveData "tunnel.out.log") `
        -ArgumentList "tunnel", "--no-autoupdate", "--url", $Local, "--http-host-header", "127.0.0.1:$Port"
    $Url = $null
    for ($i = 0; $i -lt 60 -and -not $Url; $i++) {
        Start-Sleep -Seconds 1
        if ($tunnel.HasExited) { throw "cloudflared stopped. See data\live\tunnel.log." }
        $m = Select-String -Path $TunnelLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($m) { $Url = $m.Matches[0].Value }
    }
    if (-not $Url) { throw "Cloudflare gave no tunnel address. See data\live\tunnel.log." }

    Write-Host "3/4 Checking that the tunnel asks for the password ..." -ForegroundColor Cyan
    Start-Sleep -Seconds 5   # asking too early makes Windows remember that the name does not exist
    $code = 0
    for ($i = 0; $i -lt 30 -and $code -ne 401; $i++) {
        $code = Get-Status "$Url/api/projects"
        if ($code -eq 200) { throw "The tunnel answers WITHOUT a password. Going offline again." }
        if ($code -ne 401) { Start-Sleep -Seconds 3 }
    }
    if ($code -ne 401) { throw "The tunnel does not answer (last status $code). See data\live\tunnel.log." }

    Write-Host "4/4 Updating the website (about a minute) ..." -ForegroundColor Cyan
    Push-Location (Join-Path $Root "frontend")
    try {
        $ErrorActionPreference = "Continue"
        & npx.cmd --yes vercel@latest deploy --prod --yes --build-env "VITE_API_URL=$Url" *> (Join-Path $LiveData "vercel.log")
        $deployed = $LASTEXITCODE
        $ErrorActionPreference = "Stop"
    } finally { Pop-Location }
    if ($deployed -ne 0) { throw "The website could not be updated. See data\live\vercel.log (signed in? npx vercel login)." }

    Write-Host ""
    Write-Host "LIVE: $Site" -ForegroundColor Green
    Write-Host "Password: the BOOKPILOT_LIVE_PASSWORD line in $EnvFile"
    Write-Host "Keep this window open and the PC awake. Close the window or press Ctrl+C to go offline."
    while (-not $server.HasExited -and -not $tunnel.HasExited) { Start-Sleep -Seconds 2 }
    Write-Host "BookPilot or the tunnel stopped; the website is offline. Logs: data\live" -ForegroundColor Yellow
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    foreach ($p in $tunnel, $server) {
        if ($p -and -not $p.HasExited) { & taskkill.exe /PID $p.Id /T /F *> $null }
    }
}
