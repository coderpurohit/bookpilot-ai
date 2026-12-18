"""Application configuration.

All paths are resolved relative to the repository root unless overridden by
environment variables (prefix ``BOOKPILOT_``). Everything runs locally; no
paid services are required.
"""
from __future__ import annotations

import os
import shutil
import sys
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]
ASSETS_DIR = Path(__file__).resolve().parent / "assets"

# Playwright's Chromium for the KDP window lives in the project (tools/ms-playwright, put there by
# setup.ps1) rather than in %LOCALAPPDATA%: a browser installed there from one app or user account
# can be invisible to BookPilot started from another ("Executable doesn't exist").
_PROJECT_BROWSERS = REPO_ROOT / "tools" / "ms-playwright"
if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and _PROJECT_BROWSERS.exists():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_PROJECT_BROWSERS)


def _default_tesseract() -> str:
    found = shutil.which("tesseract")
    if found:
        return found
    if sys.platform == "win32":
        for candidate in (
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
        ):
            if Path(candidate).exists():
                return candidate
    return "tesseract"


def _default_java() -> str:
    """Java on PATH, else the portable JRE that setup puts in tools/jre (no admin rights needed)."""
    found = shutil.which("java")
    if found:
        return found
    bundled = REPO_ROOT / "tools" / "jre" / "bin" / ("java.exe" if sys.platform == "win32" else "java")
    return str(bundled) if bundled.exists() else "java"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOOKPILOT_", env_file=str(REPO_ROOT / ".env"), extra="ignore")

    data_dir: Path = REPO_ROOT / "data"
    tools_dir: Path = REPO_ROOT / "tools"
    host: str = "127.0.0.1"
    port: int = 8000
    # Browser origins allowed to call the API from another site, e.g. the Vercel frontend.
    # BOOKPILOT_CORS_ORIGINS takes a comma-separated list (or a JSON list):
    #   BOOKPILOT_CORS_ORIGINS=https://bookpilot.vercel.app,http://localhost:5173
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Password login (see app/auth.py). Empty = no login, for use on this PC only. scripts/go-live.ps1
    # sets it for the copy that is reachable from the internet.
    password: str = ""

    # Host names besides 127.0.0.1/localhost under which this server may be opened (comma-separated),
    # e.g. your own tunnel's name. Requests for any other name are refused. See app/security.py.
    allowed_hosts: str = ""

    @property
    def allowed_host_list(self) -> list[str]:
        return [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        raw = (self.cors_origins or "").strip()
        if raw.startswith("["):
            import json
            items = json.loads(raw)
        else:
            items = raw.split(",")
        return [str(o).strip().rstrip("/") for o in items if str(o).strip()]

    # Upload limits. KDP converts manuscripts up to 650 MB; we accept PDFs up to
    # this size so large scanned books still work locally.
    max_upload_mb: int = 650

    # OCR
    tesseract_cmd: str = _default_tesseract()
    ocr_languages: str = "eng"
    ocr_dpi: int = 300
    ocr_page_timeout_s: int = 120

    # Local AI (Ollama). If unavailable, rule-based fallbacks are used.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:14b"  # ~84 tokens/s on an RTX 5070 Ti 16 GB; laptops: qwen2.5:3b-instruct
    ollama_timeout_s: int = 180

    # Book writing (Writer mode). A bigger local model writes better prose; it must be pulled
    # in Ollama first (e.g. `ollama pull qwen2.5:7b-instruct`). Empty = use ollama_model.
    writer_model: str = "qwen3:14b"
    writer_section_words: int = 650  # words per generation call; small models stay coherent at this size
    writer_temperature: float = 0.7
    writer_budget_minutes: int = 75  # share of the 120-minute target planned for writing
    writer_context_tokens: int = 8192

    # EPUBCheck (Java). Either the official distribution (epubcheck.jar with
    # lib/ beside it) or a directory of jars (lib/*.jar) is supported.
    java_cmd: str = _default_java()
    epubcheck_timeout_s: int = 300

    # Kindle Previewer 3 (optional, Windows/macOS desktop app)
    kindle_previewer_path: str | None = None

    # KDP browser automation
    kdp_base_url: str = "https://kdp.amazon.com/en_US"
    kdp_headless: bool = False  # Must stay visible: the user signs in themselves.
    kdp_processing_timeout_s: int = 1800
    kdp_browser_channel: str | None = None  # e.g. "chrome" or "msedge" to use an installed browser
    # False (default): every new KDP connection starts signed out, so Amazon asks for the email and
    # password each time and any account can be used. True: stay signed in between connections.
    kdp_remember_login: bool = False
    kdp_browser_executable: str | None = None  # explicit Chromium/Chrome path (optional)

    workflow_target_minutes: int = 120

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bookpilot.db"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def kdp_profile_dir(self) -> Path:
        return self.data_dir / "kdp_browser_profile"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def epubcheck_classpath(self) -> str | None:
        base = self.tools_dir / "epubcheck"
        jar = base / "epubcheck.jar"
        if jar.exists():
            return str(jar)
        lib = base / "lib"
        if lib.exists() and any(lib.glob("epubcheck-*.jar")):
            return str(lib / "*")
        env = os.environ.get("EPUBCHECK_JAR")
        if env and Path(env).exists():
            return env
        return None

    def kindle_previewer(self) -> str | None:
        if self.kindle_previewer_path and Path(self.kindle_previewer_path).exists():
            return self.kindle_previewer_path
        candidates = []
        if sys.platform == "win32":
            candidates = [
                os.path.expandvars(r"%LOCALAPPDATA%\Amazon\Kindle Previewer 3\Kindle Previewer 3.exe"),
                r"C:\Program Files\Amazon\Kindle Previewer 3\Kindle Previewer 3.exe",
                r"C:\Program Files (x86)\Amazon\Kindle Previewer 3\Kindle Previewer 3.exe",
            ]
        elif sys.platform == "darwin":
            candidates = ["/Applications/Kindle Previewer 3.app/Contents/MacOS/Kindle Previewer 3"]
        for c in candidates:
            if Path(c).exists():
                return c
        return None


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    for d in (s.data_dir, s.projects_dir, s.log_dir):
        d.mkdir(parents=True, exist_ok=True)
    return s
