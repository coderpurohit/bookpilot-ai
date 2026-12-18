"""Local LLM access through Ollama (no paid APIs).

Every caller must handle ``None`` (Ollama down, model missing, invalid JSON)
by falling back to rule-based logic.
"""
from __future__ import annotations

import json
import re
import logging
import threading
import time
from typing import Any

import httpx

from ..config import get_settings

log = logging.getLogger("bookpilot.llm")

_status_cache: tuple[float, dict] | None = None


def status(force: bool = False) -> dict[str, Any]:
    global _status_cache
    if not force and _status_cache and time.monotonic() - _status_cache[0] < 15:
        return _status_cache[1]
    s = get_settings()
    result: dict[str, Any] = {"url": s.ollama_url, "model": s.ollama_model}
    try:
        r = httpx.get(f"{s.ollama_url}/api/tags", timeout=3)
        r.raise_for_status()
        info = r.json().get("models", [])
        models = [m.get("name") for m in info]
        result["models_info"] = [{"name": m.get("name"), "size_gb": round((m.get("size") or 0) / 1e9, 2),
                                  "params": (m.get("details") or {}).get("parameter_size")} for m in info]
        inst = lambda n: any(m == n or m == f"{n}:latest" for m in models)  # noqa: E731
        candidates = [s.ollama_model, s.writer_model.strip(), *(n for n, _, _ in WRITER_MODELS)]
        using = next((n for n in candidates if n and inst(n)), None)
        result.update(available=True, models=models, model_installed=bool(using), using=using)
        if using and using != s.ollama_model:
            result["model"] = using
        if not using:
            result["hint"] = f"Run: ollama pull {s.writer_model.strip() or s.ollama_model}"
    except Exception as e:  # noqa: BLE001
        result.update(available=False, model_installed=False, error=str(e),
                      hint="Install Ollama from https://ollama.com and run: ollama serve")
    _status_cache = (time.monotonic(), result)
    return result


def usable(model: str | None = None) -> bool:
    st = status()
    if not st.get("available"):
        return False
    return model_installed(model or default_model())


def default_model() -> str:
    """The model for metadata, structuring and other small jobs: the configured one if installed,
    otherwise any installed writing model (e.g. only qwen2.5:1.5b-instruct was pulled)."""
    s = get_settings()
    if not status().get("available"):
        return s.ollama_model
    for name in (s.ollama_model, writer_model(), *(n for n, _, _ in WRITER_MODELS)):
        if name and model_installed(name):
            return name
    return s.ollama_model


def model_installed(model: str) -> bool:
    models = status().get("models") or []
    return any(m == model or m == f"{model}:latest" for m in models)


# Small instruct models that write well enough for Writer mode, smallest first.
# (name, approx download, note) — shown in the model picker.
WRITER_MODELS = [
    ("qwen2.5:1.5b-instruct", "1.0 GB", "Fastest. ~2x the speed of 3B; good for 8 GB laptops. Prose needs a closer edit."),
    ("qwen2.5:3b-instruct", "1.9 GB", "Balanced. Noticeably better prose; still fine on 8 GB."),
    ("llama3.2:3b", "2.0 GB", "Alternative 3B with a more natural English style."),
    ("qwen3:14b", "9.3 GB", "Best prose. Needs a GPU with 12+ GB VRAM (~84 tokens/s on an RTX 5070 Ti)."),
]


def writer_model() -> str:
    s = get_settings()
    return s.writer_model.strip() or s.ollama_model


class LLMError(RuntimeError):
    """The local model could not produce text (not running, model missing, timeout)."""


# One request to the model at a time. On a laptop CPU two jobs at once (e.g. writing while metadata is
# suggested) each run at half speed, and both look stuck; queued, each runs at full speed.
_GEN_LOCK = threading.Lock()


# Model families that "think" before answering unless told not to. Thinking would spend the token
# budget (num_predict) and minutes of the 120-minute target on hidden reasoning, so it is switched off.
_THINKING_PREFIXES = ("qwen3", "deepseek-r1", "magistral")


def _think_opts(model: str) -> dict:
    name = (model or "").lower()
    return {"think": False} if name.startswith(_THINKING_PREFIXES) else {}


def _ctx() -> int:
    """The same context size for every request: Ollama reloads the model whenever num_ctx changes."""
    return get_settings().writer_context_tokens


def chat_text(system: str, user: str, *, model: str | None = None, temperature: float = 0.7,
              max_tokens: int = 1200, num_ctx: int | None = None, on_token=None) -> dict:
    """Generate prose with the local model, streaming so progress and speed are real.

    Returns {"text", "tokens", "seconds", "tokens_per_s"}; raises LLMError on failure
    (unlike chat_json, prose has no rule-based fallback: the caller must stop and say so).
    """
    s = get_settings()
    model = model or writer_model()
    if not usable(model):
        st = status(force=True)
        if not st.get("available"):
            raise LLMError("Ollama is not running. Start it (ollama serve) and retry.")
        raise LLMError(f"The model '{model}' is not installed. Run: ollama pull {model}")
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": True,
        "keep_alive": "30m",
        "options": {"temperature": temperature, "num_predict": max_tokens,
                    "num_ctx": _ctx(), "repeat_penalty": 1.1},
        **_think_opts(model),
    }
    parts: list[str] = []
    final: dict = {}
    started = time.monotonic()
    try:
        with _GEN_LOCK, httpx.stream("POST", f"{s.ollama_url}/api/chat", json=payload,
                                     timeout=httpx.Timeout(s.ollama_timeout_s, connect=10)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                msg = json.loads(line)
                if msg.get("error"):
                    raise LLMError(str(msg["error"]))
                piece = (msg.get("message") or {}).get("content", "")
                if piece:
                    parts.append(piece)
                    if on_token:
                        on_token(len(parts))
                if msg.get("done"):
                    final = msg
                    break
    except LLMError:
        raise
    except Exception as e:  # noqa: BLE001
        raise LLMError(f"Local model request failed: {e}") from e
    seconds = time.monotonic() - started
    tokens = int(final.get("eval_count") or len(parts))
    eval_s = (final.get("eval_duration") or 0) / 1e9
    return {"text": "".join(parts).strip(), "tokens": tokens, "seconds": round(seconds, 2),
            "tokens_per_s": round(tokens / eval_s, 2) if eval_s else round(tokens / max(seconds, 0.001), 2)}


last_json_error = ""


class _JsonEnd:
    """Follows a streamed JSON answer and says when the top-level value has closed. Small models in
    JSON mode often keep emitting whitespace (or repeat themselves) after a complete answer until
    num_predict runs out — minutes of waiting on a laptop."""

    def __init__(self) -> None:
        self.depth, self.started, self.in_str, self.esc, self.blank = 0, False, False, False, 0

    def feed(self, piece: str) -> bool:
        for ch in piece:
            if ch.isspace() and not self.in_str:
                self.blank += 1
                if self.blank > 300:
                    return True
                continue
            self.blank = 0
            if self.in_str:
                if self.esc:
                    self.esc = False
                elif ch == "\\":
                    self.esc = True
                elif ch == '"':
                    self.in_str = False
                continue
            if ch == '"':
                self.in_str = True
            elif ch in "{[":
                self.depth += 1
                self.started = True
            elif ch in "}]":
                self.depth -= 1
                if self.started and self.depth <= 0:
                    return True
        return False


def repair_json(text: str):
    """Parse a model's JSON answer, salvaging one that was cut off mid-way: everything up to the
    last complete object or list is kept and the open brackets are closed."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("no JSON in the answer")
    text = text[start:]
    try:
        return json.loads(text)
    except ValueError:
        pass
    stack: list[str] = []
    in_str = esc = False
    safe, safe_stack = -1, []
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
            safe, safe_stack = i + 1, list(stack)
    if safe < 0:
        raise ValueError("the answer was cut off before any complete part")
    return json.loads(text[:safe] + "".join(reversed(safe_stack)))


def chat_json(system: str, user: str, *, temperature: float = 0.2, max_tokens: int = 1500,
              model: str | None = None, num_ctx: int = 8192) -> dict | list | None:
    """Ask the local model for a JSON answer. Returns None on any failure (the reason is kept in
    last_json_error). The answer is streamed, so a slow computer is never cut off by a total time
    limit: only by the model going silent for ollama_timeout_s."""
    global last_json_error
    last_json_error = ""
    if not usable(model):
        last_json_error = "Ollama is not running or the model is not installed"
        return None
    s = get_settings()
    model = model or default_model()
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "format": "json",
        "stream": True,
        "keep_alive": "30m",
        "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": _ctx()},
        **_think_opts(model),
    }
    parts: list[str] = []
    watch = _JsonEnd()
    try:
        with _GEN_LOCK, httpx.stream("POST", f"{s.ollama_url}/api/chat", json=payload,
                                     timeout=httpx.Timeout(s.ollama_timeout_s, connect=10)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                msg = json.loads(line)
                if msg.get("error"):
                    raise RuntimeError(str(msg["error"]))
                piece = (msg.get("message") or {}).get("content", "")
                parts.append(piece)
                if msg.get("done") or watch.feed(piece):
                    # The JSON answer is complete (or the model only pads with whitespace): stop here.
                    # Closing the stream makes Ollama stop generating, so nothing runs on in the background.
                    break
    except Exception as e:  # noqa: BLE001
        last_json_error = f"Ollama request failed: {e}"
        log.warning(last_json_error)
        if not parts:
            return None
    try:
        return repair_json("".join(parts))
    except ValueError as e:
        last_json_error = f"the model's answer was not valid JSON ({e})"
        log.warning(last_json_error)
        return None


def source_label() -> str:
    return f"ollama:{default_model()}"
