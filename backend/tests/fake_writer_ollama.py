"""A stand-in for Ollama that behaves like a writing model: plans, streamed prose, summaries.

Used by the Writer-mode tests and for UI walk-throughs without a GPU. Its prose is
generated deterministically from words in the prompt, so it is obviously not a real
book, but it exercises every code path (JSON plans, streaming, token stats, resume).

Run standalone:  python tests/fake_writer_ollama.py 11500
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer

MODEL = "qwen2.5:3b-instruct"
CALLS: list[dict] = []
SETTINGS = {"delay": 0.0, "fail_after": None, "bad_plan_first": False}

PLAN = {
    "title": "The Light at the End of the Road",
    "subtitle": "What a Small Harbour Teaches About Patience and Purpose",
    "premise": "A small town at the end of the coast road keeps its lights burning. Its habits of care and "
               "patience show how ordinary people build meaning.",
}


def _plan(n: int) -> dict:
    heads = ["The Road Ends Here", "Keepers of the Light", "Reading the Tide", "Work Done Slowly",
             "The Night Crossing", "What the Wind Allows", "Small Rituals", "Stories We Keep",
             "Leaving and Returning", "The Long View", "Inheritance", "Carry the Light"]
    return {**PLAN, "chapters": [
        {"title": heads[i % len(heads)], "goal": f"Show lesson {i + 1} from the harbour.",
         "sections": [{"heading": f"{['Morning', 'Evening', 'Harbour'][j]} lesson {i + 1}", "point": f"Point {j + 1} of chapter {i + 1}."} for j in range(3)]}
        for i in range(n)]}


def _prose(prompt: str, words: int) -> str:
    vocab = [w for w in re.findall(r"[a-z]{4,}", prompt.lower()) if w not in ("about", "words", "write")]
    rnd = random.Random(len(prompt))
    vocab = vocab or ["harbour", "light", "patience"]
    paras, left = [], words
    while left > 0:
        n = min(left, rnd.randint(60, 110))
        sent, out = [], []
        for _ in range(n):
            sent.append(rnd.choice(vocab))
            if len(sent) >= rnd.randint(9, 16):
                out.append(" ".join(sent).capitalize() + ".")
                sent = []
        if sent:
            out.append(" ".join(sent).capitalize() + ".")
        paras.append(" ".join(out))
        left -= n
    return "\n\n".join(paras)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self._json({"models": [{"name": MODEL, "size": 1986000000}, {"name": "qwen2.5:1.5b-instruct", "size": 986000000}]})

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        user = req["messages"][-1]["content"]
        system = req["messages"][0]["content"]
        CALLS.append({"model": req.get("model"), "json": req.get("format") == "json", "stream": req.get("stream"),
                      "system": system[:400], "user_head": user[:120]})
        if SETTINGS["fail_after"] is not None and len(CALLS) > SETTINGS["fail_after"]:
            self._json({"error": "model crashed (simulated)"}, 500)
            return
        if req.get("format") == "json":
            if "Design the book" in user:
                if SETTINGS["bad_plan_first"] and sum(1 for c in CALLS if "Design the book" in c["user_head"]) == 1:
                    self._json({"message": {"content": "{\"title\": \"x\"}"}})
                    return
                n = int(re.search(r"exactly (\d+) chapters", user).group(1))
                self._json({"message": {"content": json.dumps(_plan(n))}})
            elif "Plan 3 or 4 sections" in user:
                k = re.search(r"plan chapter (\d+)", user).group(1)
                self._json({"message": {"content": json.dumps({"sections": [
                    {"heading": f"{w} of part {k}", "point": f"What {w.lower()} teaches in chapter {k}."}
                    for w in ("Dawn", "Tide", "Lantern")]})}})
            elif "Summarise" in system:
                self._json({"message": {"content": json.dumps({"summary": "The chapter makes its point clearly."})}})
            else:
                self._json({"message": {"content": "{}"}})
            return
        m = re.search(r"about (\d+) (?:more )?words", user)
        text = _prose(user, int(m.group(1)) if m else 60)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        pieces = re.findall(r"\S+\s*", text)
        for i in range(0, len(pieces), 8):
            chunk = "".join(pieces[i:i + 8])
            self.wfile.write((json.dumps({"message": {"content": chunk}, "done": False}) + "\n").encode())
            if SETTINGS["delay"]:
                time.sleep(SETTINGS["delay"])
        tokens = int(len(pieces) * 1.35)
        self.wfile.write((json.dumps({"done": True, "eval_count": tokens,
                                      "eval_duration": int(tokens / 40 * 1e9)}) + "\n").encode())


def serve(port: int = 0) -> HTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    srv = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 11500)
    print(f"fake writer model on http://127.0.0.1:{srv.server_port}")
    srv.serve_forever()
