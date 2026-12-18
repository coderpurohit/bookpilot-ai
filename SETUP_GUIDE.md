# Setup guide

BookPilot AI runs entirely on your computer. These steps target **Windows 11**. A macOS/Linux
section is at the end.

## 1. Requirements

| Component | Needed for | Version | Install on Windows 11 |
|---|---|---|---|
| Python | backend | 3.11 – 3.13 | `winget install Python.Python.3.12` |
| Node.js | building the UI | 18+ (LTS) | `winget install OpenJS.NodeJS.LTS` |
| Java | EPUBCheck validation | 11+ | `winget install EclipseAdoptium.Temurin.21.JRE` |
| Tesseract OCR | scanned PDF pages | 5.x | `winget install UB-Mannheim.TesseractOCR` |
| Ollama | optional local AI | latest | `winget install Ollama.Ollama` |
| Kindle Previewer 3 | optional extra check | latest | free download from Amazon's Kindle Previewer page |

Hardware: 8 GB RAM works. 16 GB is comfortable if you use Ollama. Leave at least 5 GB of free disk
space: Chromium, the Ollama model and your project files.

After installing, **close and reopen PowerShell** so new programs are on `PATH`. Check them with:

```powershell
python --version
```

```powershell
node --version
```

```powershell
java -version
```

```powershell
tesseract --version
```

Tesseract is also found automatically in `C:\Program Files\Tesseract-OCR\` even if it isn't on
`PATH`. For non-English books, add the language data in the Tesseract installer (for example
"French"). Then set `BOOKPILOT_OCR_LANGUAGES=eng+fra` in `.env`.

## 2. Install BookPilot AI

From the `kindle` folder in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

The script:

1. Checks the prerequisites and warns about anything optional that's missing.
2. Creates `backend\.venv` and installs the Python packages from `backend\requirements.txt`.
3. Runs `python -m playwright install chromium` to get the browser used for KDP.
4. Downloads the official **W3C EPUBCheck 5.3.0** release from GitHub into `tools\epubcheck`.
5. Runs `npm ci` and `npm run build` in `frontend\`.
6. Creates `.env` from `.env.example`.

You can run it again at any time. It is idempotent.

### Manual install (if you prefer)

```powershell
cd backend
```

```powershell
py -3.12 -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

```powershell
cd ..\frontend
```

```powershell
npm ci
```

```powershell
npm run build
```

For EPUBCheck, download `epubcheck-5.3.0.zip` from https://github.com/w3c/epubcheck/releases. Extract
it and rename the folder so that `tools\epubcheck\epubcheck.jar` exists.

## 3. Optional: local AI with Ollama

```powershell
ollama pull qwen3:14b
```

The model is about 2 GB and downloads once. Ollama runs as a background service after installation.
`start.ps1` also starts it if needed. The dashboard's **Local toolchain** card shows whether it is
detected.

Without Ollama, everything still works. Chapter detection and metadata suggestions use the
rule-based engines, and the UI labels suggestions as "rule-based". To use a different model, set
`BOOKPILOT_OLLAMA_MODEL` in `.env`, for example `qwen2.5:7b-instruct` if you have the RAM.

**Write mode needs Ollama.** By default it writes with the small, fast **Qwen 2.5 1.5B** model
(about 1 GB, comfortable on an 8 GB laptop):

```powershell
ollama pull qwen2.5:1.5b-instruct
```

The Writer tab has a **Writing model** picker that lists the installed models, so you can switch with
one click (it re-plans the book and re-measures speed):

| Model | Download | When to use |
|---|---|---|
| `qwen2.5:1.5b-instruct` | 1.0 GB | Fastest; 8 GB laptops; prose needs a closer edit |
| `qwen2.5:3b-instruct` | 1.9 GB | Better prose, about half the speed; still fine on 8 GB |
| `qwen3:14b` (default) | 9.3 GB | Best prose; needs a 12+ GB GPU (~84 tokens/s on an RTX 5070 Ti 16 GB) |
| `llama3.2:3b` | 2.0 GB | Alternative 3B with a more natural English style |

To change the default for new books, set `BOOKPILOT_WRITER_MODEL` in `.env`. The Writer tab shows
the measured speed and estimated writing time before you approve the plan.

## 4. Start

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

This starts the server at **http://127.0.0.1:8000** and opens the dashboard. Keep the PowerShell
window open, and press `Ctrl+C` to stop.

The equivalent manual command:

```powershell
cd backend
```

```powershell
.\.venv\Scripts\python.exe run.py
```

Don't start the server with `uvicorn --reload` on Windows. Reload mode switches the asyncio event
loop and breaks the KDP browser automation. `run.py` sets the correct loop policy.

**Development mode** (UI hot reload at http://localhost:5173):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

## 5. Configuration (`.env`)

All settings are optional. See `.env.example` for the full list. The most useful ones:

| Setting | Default | Purpose |
|---|---|---|
| `BOOKPILOT_DATA_DIR` | `kindle\data` | Database, projects, logs, KDP browser profile |
| `BOOKPILOT_PORT` | `8000` | Web port |
| `BOOKPILOT_TESSERACT_CMD` | auto-detected | Path to `tesseract.exe` |
| `BOOKPILOT_OCR_LANGUAGES` | `eng` | Tesseract languages, e.g. `eng+deu` |
| `BOOKPILOT_OLLAMA_MODEL` | `qwen3:14b` | Local model (needs a 12+ GB GPU; on a laptop use `qwen2.5:3b-instruct`) |
| `BOOKPILOT_JAVA_CMD` | `java` on PATH | Java for EPUBCheck |
| `BOOKPILOT_KINDLE_PREVIEWER_PATH` | auto-detected | Kindle Previewer 3 executable |
| `BOOKPILOT_KDP_BROWSER_CHANNEL` | (Playwright Chromium) | `msedge` or `chrome` to use an installed browser |

Restart the server after changing `.env`.

## 6. Where your data lives

```
data\
  bookpilot.db              SQLite database (projects, chapters, metadata, tasks, KDP status, logs)
  logs\bookpilot.log        server log
  kdp_browser_profile\      the KDP browser's cookies (your signed-in session). Keep private.
  projects\<id>\
    original\               your PDF (read-only copy)
    extracted\              per-page extraction JSON, chapter backups
    images\                 images extracted from the PDF
    covers\                 generated/uploaded covers (JPEG + SVG)
    builds\vNNN\            each EPUB version + its cover.jpg
    qa\                     EPUBCheck reports
    kdp\                    screenshots captured during KDP automation (evidence)
```

Large files stay on disk. The database stores only references to them. To back up, copy `data\`
while the server is stopped. To sign out of KDP locally, delete `data\kdp_browser_profile\`, or
call `POST /api/kdp/forget-session?confirm=true`.

## macOS / Linux

Use `brew install python node openjdk tesseract ollama` on macOS, or your distribution's packages.
Then run:

```bash
./scripts/setup.sh
```

```bash
cd backend && .venv/bin/python run.py
```
