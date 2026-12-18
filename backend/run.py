"""Start the BookPilot AI backend.

    python run.py            # http://127.0.0.1:8000

Runs without auto-reload on purpose: on Windows, uvicorn's reload mode switches
to a selector event loop that cannot start Playwright's browser driver.
"""
import asyncio
import sys

import uvicorn

if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    from app.config import get_settings

    s = get_settings()
    uvicorn.run("app.main:app", host=s.host, port=s.port, reload="--reload" in sys.argv, log_level="info")
