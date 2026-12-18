import os
import sys
import shutil
import atexit
import tempfile
from pathlib import Path

import pytest

# Isolated data directory for the whole test session (set before app modules import settings).
_TMP = Path(tempfile.mkdtemp(prefix="bookpilot-tests-"))
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["BOOKPILOT_DATA_DIR"] = str(_TMP / "data")
os.environ.setdefault("BOOKPILOT_OLLAMA_URL", "http://127.0.0.1:9")  # unreachable unless a test overrides
# The fake Ollama in the tests serves these small models; pin them so a developer's .env
# (e.g. BOOKPILOT_OLLAMA_MODEL=qwen3:14b) or the app default does not leak into the tests.
os.environ["BOOKPILOT_OLLAMA_MODEL"] = "qwen2.5:3b-instruct"
os.environ["BOOKPILOT_WRITER_MODEL"] = "qwen2.5:1.5b-instruct"

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE / "fixtures"))


@pytest.fixture(scope="session")
def sample_pdf() -> Path:
    from make_sample_pdf import build

    p = _TMP / "sample.pdf"
    if not p.exists():
        build(str(p))
    return p


@pytest.fixture(scope="session")
def db_ready():
    from app.database import init_db
    from app.pipeline import register_jobs

    init_db()
    register_jobs()
    return True


class FakeCtx:
    def __init__(self, checkpoint=None, stop_after=None):
        self.checkpoint = dict(checkpoint or {})
        self.stop_after = stop_after
        self.calls = 0
        self.logs = []

    def check(self):
        pass

    def progress(self, current, total, label=None, force=False):
        if self.stop_after is not None and current >= self.stop_after:
            raise KeyboardInterrupt("simulated crash")

    def save_checkpoint(self, **kw):
        self.checkpoint.update(kw)

    def log(self, msg, level="info", **kw):
        self.logs.append((level, msg))


@pytest.fixture(scope="session")
def fake_ctx():
    return FakeCtx
