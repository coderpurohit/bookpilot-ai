#!/usr/bin/env bash
# BookPilot AI - setup for macOS / Linux (Windows users: scripts/setup.ps1).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EPUBCHECK_VERSION=5.3.0

command -v python3 >/dev/null || { echo "Python 3.11+ is required"; exit 1; }
command -v node >/dev/null || { echo "Node.js 18+ is required"; exit 1; }
command -v java >/dev/null || echo "WARNING: Java not found - EPUBCheck validation needs Java 11+"
command -v tesseract >/dev/null || echo "WARNING: Tesseract not found - scanned pages cannot be OCR'd"
command -v ollama >/dev/null || echo "NOTE: Ollama not found (optional) - rule-based fallbacks will be used"

cd "$ROOT/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install chromium

if [ ! -f "$ROOT/tools/epubcheck/epubcheck.jar" ]; then
  tmp="$(mktemp -d)"
  curl -fsSL -o "$tmp/e.zip" "https://github.com/w3c/epubcheck/releases/download/v$EPUBCHECK_VERSION/epubcheck-$EPUBCHECK_VERSION.zip"
  unzip -q "$tmp/e.zip" -d "$tmp"
  mkdir -p "$ROOT/tools" && rm -rf "$ROOT/tools/epubcheck"
  mv "$tmp/epubcheck-$EPUBCHECK_VERSION" "$ROOT/tools/epubcheck"
  rm -rf "$tmp"
fi

cd "$ROOT/frontend"
if [ -f package-lock.json ]; then npm ci; else npm install; fi
npm run build
[ -f "$ROOT/.env" ] || cp "$ROOT/.env.example" "$ROOT/.env"
echo "Done. Start with: cd backend && .venv/bin/python run.py   (then open http://127.0.0.1:8000)"
