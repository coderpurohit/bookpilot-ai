<#
  BookPilot AI - make the Vercel website work, using this PC as the backend.

      powershell -ExecutionPolicy Bypass -File .\scripts\go-live.ps1

  Runs a separate, password-protected BookPilot (port 8001, data in data\live), opens a Cloudflare
  tunnel to it and redeploys the website with the tunnel's address. Your normal BookPilot and its
  books are not touched. Keep this window open; close it or press Ctrl+C to go offline.
  While it runs the PC does not go to sleep, and BookPilot or the tunnel is restarted if it stops.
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
    # HTTP status of a GET; 0 when nothing answers. A tunnel is asked through Cloudflare's
    # address, without looking up its own name: a new name takes up to a minute to exist, and whoever asks
    # for it earlier is told for much longer that there is no such site.
    $via = if ($Url -like "*.trycloudflare.com*") { @("--connect-to", "::api.trycloudflare.com:443") } else { @() }
    $code = & curl.exe -s -o NUL -m 15 @via -w "%{http_code}" $Url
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
$free = (Get-Item $Root).PSDrive.Free / 1GB
if ($free -lt 3) {
    Write-Host ("Only {0:N1} GB free on this drive. BookPilot stops working when it is full: please free some space." -f $free) -ForegroundColor Yellow
}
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

$script:server = $null; $script:tunnel = $null; $script:Url = $null

function Stop-Tree($Process) {
    # Not taskkill: after Ctrl+C PowerShell no longer runs other programs. Python's venv launcher takes the
    # real Python process with it.
    if ($Process -and -not $Process.HasExited) { try { $Process.Kill(); [void]$Process.WaitForExit(5000) } catch { } }
}

function Start-Backend {
    Stop-Tree $script:server
    $settings = @{ PASSWORD = $Password; PORT = "$Port"; HOST = "127.0.0.1"; DATA_DIR = $LiveData; CORS_ORIGINS = $Site }
    foreach ($k in $settings.Keys) { Set-Item "Env:BOOKPILOT_$k" $settings[$k] }
    foreach ($log in "server.out.log", "server.err.log") {   # keep the log of the run before, to see why it stopped
        $file = Join-Path $LiveData $log
        if (Test-Path $file) { Move-Item -Force $file "$file.old" -ErrorAction SilentlyContinue }
    }
    $script:server = Start-Process -FilePath $VenvPy -ArgumentList "run.py" -WorkingDirectory $Backend -NoNewWindow -PassThru `
        -RedirectStandardOutput (Join-Path $LiveData "server.out.log") -RedirectStandardError (Join-Path $LiveData "server.err.log")
    foreach ($k in $settings.Keys) { Remove-Item "Env:BOOKPILOT_$k" }
    for ($i = 0; $i -lt 60 -and (Get-Status "$Local/api/auth/status") -ne 200; $i++) { Start-Sleep -Milliseconds 500 }
    if ((Get-Status "$Local/api/projects") -ne 401) { throw "BookPilot did not start with its password. See data\live\server.err.log." }
}

function Start-Tunnel {
    Stop-Tree $script:tunnel
    if (Test-Path $TunnelLog) { Remove-Item $TunnelLog }
    # The rewritten Host header keeps BookPilot's own check for unknown host names in place.
    $script:tunnel = Start-Process -FilePath $Cloudflared -NoNewWindow -PassThru -RedirectStandardError $TunnelLog `
        -RedirectStandardOutput (Join-Path $LiveData "tunnel.out.log") `
        -ArgumentList "tunnel", "--no-autoupdate", "--url", $Local, "--http-host-header", "127.0.0.1:$Port"
    $new = $null
    for ($i = 0; $i -lt 60 -and -not $new; $i++) {
        Start-Sleep -Seconds 1
        if ($script:tunnel.HasExited) { throw "cloudflared stopped. See data\live\tunnel.log." }
        $m = Select-String -Path $TunnelLog -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($m) { $new = $m.Matches[0].Value }
    }
    if (-not $new) { throw "Cloudflare gave no tunnel address. See data\live\tunnel.log." }
    $code = 0
    for ($i = 0; $i -lt 30 -and $code -ne 401; $i++) {
        Start-Sleep -Seconds 3
        $code = Get-Status "$new/api/projects"
        if ($code -eq 200) { throw "The tunnel answers WITHOUT a password. Going offline again." }
    }
    if ($code -ne 401) { throw "The tunnel does not answer (last status $code). See data\live\tunnel.log." }
    $script:Url = $new
}

function Update-Site {
    Push-Location (Join-Path $Root "frontend")
    try {
        $ErrorActionPreference = "Continue"
        & npx.cmd --yes vercel@latest deploy --prod --yes --build-env "VITE_API_URL=$($script:Url)" *> (Join-Path $LiveData "vercel.log")
        if ($LASTEXITCODE -ne 0) { throw "The website could not be updated. See data\live\vercel.log (signed in? npx vercel login)." }
    } finally { Pop-Location }
}

function Write-Note([string]$Text, [string]$Color = "Yellow") {
    Write-Host "$(Get-Date -Format 'HH:mm:ss') $Text" -ForegroundColor $Color
    Add-Content -Path (Join-Path $LiveData "go-live.log") -Value "$(Get-Date -Format 's') $Text" -Encoding utf8
}

# Keep the PC awake while this window is open (the screen may still turn off). Changes no Windows setting.
$power = Add-Type -Name Power -Namespace BookPilot -PassThru -MemberDefinition `
    '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);'
$power::SetThreadExecutionState([uint32]2147483649) | Out-Null   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED

try {
    Write-Host "1/3 Starting the live BookPilot on port $Port ..." -ForegroundColor Cyan
    Start-Backend
    Write-Host "2/3 Opening the tunnel and checking that it asks for the password ..." -ForegroundColor Cyan
    Start-Tunnel
    Write-Host "3/3 Updating the website (about a minute) ..." -ForegroundColor Cyan
    Update-Site
    Write-Host ""
    Write-Note "LIVE: $Site" "Green"
    Write-Host "Password: the BOOKPILOT_LIVE_PASSWORD line in $EnvFile"
    Write-Host "Keep this window open. Close it or press Ctrl+C to go offline."

    # Watchdog: look every 10 seconds, repair what stopped, keep trying.
    $misses = 0; $slow = 0; $published = $script:Url
    while ($true) {
        Start-Sleep -Seconds 10
        try {
            $slow = if ((Get-Status "$Local/api/auth/status") -eq 200) { 0 } else { $slow + 1 }
            if ($script:server.HasExited -or $slow -ge 6) {   # gone, or no answer for a minute or more
                Write-Note "BookPilot stopped answering; starting it again."
                Start-Backend; $slow = 0
                Write-Note "BookPilot is back." "Green"
            }
            $misses = if ((Get-Status "$($script:Url)/api/auth/status") -eq 200) { 0 } else { $misses + 1 }
            # cloudflared reconnects by itself after a short network problem and then keeps its address.
            if ($script:tunnel.HasExited -or ($misses -ge 9 -and (Get-Status "https://www.cloudflare.com/") -gt 0)) {
                Write-Note "The tunnel is gone; opening a new one and updating the website."
                Start-Tunnel; $misses = 0
            }
            if ($published -ne $script:Url) {   # also retries an update that failed before
                Update-Site; $published = $script:Url
                Write-Note "LIVE again: $Site" "Green"
            }
        } catch {
            Write-Note "$($_.Exception.Message) Trying again."
            if ($_.Exception.Message -match "WITHOUT a password") { throw }
            Start-Sleep -Seconds 20
        }
    }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    Stop-Tree $script:tunnel
    Stop-Tree $script:server
    $power::SetThreadExecutionState([uint32]2147483648) | Out-Null
}
