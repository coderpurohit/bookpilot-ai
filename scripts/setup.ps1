<#
  BookPilot AI - one-time setup for Windows 11 (PowerShell 5.1 or 7+).

  Run from the repository root:
      powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

  What it does (all local, no paid services):
    1. Checks Python 3.11+, Node.js 18+, Java 11+, Tesseract OCR and Ollama.
    2. Creates backend\.venv and installs the Python dependencies.
    3. Installs Playwright's Chromium (used for the visible KDP browser window).
    4. Downloads the official W3C EPUBCheck 5.3.0 release into tools\epubcheck.
    5. Installs the frontend dependencies and builds the UI.
  It is safe to run again; finished steps are skipped or refreshed.
#>
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Tools = Join-Path $Root "tools"
$EpubcheckVersion = "5.3.0"

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "    OK  $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "    !   $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "    X   $msg" -ForegroundColor Red; exit 1 }
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

# ------------------------------------------------------------------ prerequisites
Step "Checking prerequisites"
$Python = $null
foreach ($candidate in @("py -3.13", "py -3.12", "py -3.11", "python")) {
    $parts = $candidate.Split(" ")
    if (-not (Have $parts[0])) { continue }
    try {
        $pyArgs = @()
        if ($parts.Length -gt 1) { $pyArgs += $parts[1] }
        $v = & $parts[0] @pyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and [version]$v -ge [version]"3.11") { $Python = $candidate; Ok "Python $v ($candidate)"; break }
    } catch { }
}
if (-not $Python) { Fail "Python 3.11+ not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH')." }

if (-not (Have "node")) { Fail "Node.js not found. Install the LTS version from https://nodejs.org/" }
$nodeMajor = [int]((node --version).TrimStart("v").Split(".")[0])
if ($nodeMajor -lt 18) { Fail "Node.js 18+ required (found $(node --version))." }
Ok "Node.js $(node --version)"

$JreDir = Join-Path $Tools "jre"
if (Have "java") { Ok "Java found (needed for EPUBCheck)" }
elseif (Test-Path (Join-Path $JreDir "bin\java.exe")) { Ok "Portable Java found in tools\jre (used for EPUBCheck)" }
else { $NeedJre = $true; Warn "Java not found. A portable Java 21 (no admin rights needed) will be put in tools\jre for EPUBCheck." }

$tess = (Have "tesseract") -or (Test-Path "C:\Program Files\Tesseract-OCR\tesseract.exe")
if ($tess) { Ok "Tesseract OCR found" }
else { Warn "Tesseract OCR not found. Scanned pages cannot be OCR'd until you install it: winget install UB-Mannheim.TesseractOCR" }

if (Have "ollama") { Ok "Ollama found (optional local AI)" }
else { Warn "Ollama not found (optional). Without it BookPilot uses rule-based structuring and metadata. Get it at https://ollama.com" }

# ------------------------------------------------------------------ backend
Step "Creating Python virtual environment (backend\.venv)"
$Venv = Join-Path $Backend ".venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    $parts = $Python.Split(" ")
    $pyArgs = @()
    if ($parts.Length -gt 1) { $pyArgs += $parts[1] }
    & $parts[0] @pyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "Could not create the virtual environment." }
}
Ok $Venv

Step "Installing Python dependencies"
& $VenvPy -m pip install --upgrade pip | Out-Null
& $VenvPy -m pip install -r (Join-Path $Backend "requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "pip install failed." }
Ok "Python dependencies installed"

Step "Installing Playwright Chromium (for the visible KDP browser window) into tools\ms-playwright"
# Kept in the project folder so BookPilot finds it however it is started (see backend/app/config.py).
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $Tools "ms-playwright"
& $VenvPy -m playwright install chromium
if ($LASTEXITCODE -ne 0) { Warn "Playwright Chromium install failed. You can instead set BOOKPILOT_KDP_BROWSER_CHANNEL=msedge in .env to use Microsoft Edge." }
else { Ok "Chromium installed" }

# ------------------------------------------------------------------ EPUBCheck
Step "Installing W3C EPUBCheck $EpubcheckVersion"
$EpubDir = Join-Path $Tools "epubcheck"
if (Test-Path (Join-Path $EpubDir "epubcheck.jar")) {
    Ok "Already installed at $EpubDir"
} else {
    New-Item -ItemType Directory -Force -Path $Tools | Out-Null
    $zip = Join-Path $env:TEMP "epubcheck-$EpubcheckVersion.zip"
    $url = "https://github.com/w3c/epubcheck/releases/download/v$EpubcheckVersion/epubcheck-$EpubcheckVersion.zip"
    Write-Host "    Downloading $url"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    $tmp = Join-Path $env:TEMP "epubcheck-extract"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive -Path $zip -DestinationPath $tmp
    if (Test-Path $EpubDir) { Remove-Item -Recurse -Force $EpubDir }
    Move-Item (Join-Path $tmp "epubcheck-$EpubcheckVersion") $EpubDir
    Remove-Item $zip, $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Ok "Installed to $EpubDir"
}

# ------------------------------------------------------------------ portable Java
if ($NeedJre) {
    Step "Installing portable Java 21 (Eclipse Temurin JRE) into tools\jre"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $api = "https://api.adoptium.net/v3/assets/latest/21/hotspot?architecture=x64&image_type=jre&os=windows&vendor=eclipse"
        $pkg = (Invoke-RestMethod -Uri $api -UseBasicParsing)[0].binary.package
        $zip = Join-Path $env:TEMP $pkg.name
        Invoke-WebRequest -Uri $pkg.link -OutFile $zip -UseBasicParsing
        if ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -ne $pkg.checksum.ToLower()) { throw "checksum mismatch" }
        $tmp = Join-Path $env:TEMP "bookpilot-jre-extract"
        if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
        Expand-Archive -Path $zip -DestinationPath $tmp
        New-Item -ItemType Directory -Force -Path $Tools | Out-Null
        Move-Item (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName $JreDir
        Remove-Item $zip, $tmp -Recurse -Force -ErrorAction SilentlyContinue
        Ok "Java installed to $JreDir"
    } catch {
        Warn "Portable Java download failed ($_). Install Java instead: winget install EclipseAdoptium.Temurin.21.JRE"
    }
}

# ------------------------------------------------------------------ frontend
Step "Installing frontend dependencies and building the UI"
Push-Location $Frontend
try {
    if (Test-Path "package-lock.json") { npm ci } else { npm install }
    if ($LASTEXITCODE -ne 0) { Fail "npm install failed." }
    npm run build
    if ($LASTEXITCODE -ne 0) { Fail "Frontend build failed." }
} finally { Pop-Location }
Ok "UI built to frontend\dist"

# ------------------------------------------------------------------ config
$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $Root ".env.example") $EnvFile
    Ok "Created .env from .env.example (edit it to change settings)"
}

Step "Setup complete"
Write-Host "Start BookPilot AI with:" -ForegroundColor Green
Write-Host "    powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1"
Write-Host "Local AI model (default, needs a 12+ GB GPU):  ollama pull qwen3:14b"
