"""Run every corpus PDF through the real API the way a user would, without typing anything:
upload → analysis → chapters → approve manuscript → accept suggested metadata → cover → EPUB → QA.
Usage: python tests/corpus/run_corpus.py <corpus_dir> [api_base]"""
from __future__ import annotations

import json, sys, time
from pathlib import Path

import httpx

D = Path(sys.argv[1]); A = (sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8079") + "/api"
EXP = json.loads((D / "corpus_expect.json").read_text())
c = httpx.Client(timeout=120)


def wait(fn, secs, what):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(1.5)
    raise TimeoutError(what)


def norm(t): return " ".join(t.lower().replace(":", " ").split())


report = {}
names = [n for n in (sys.argv[3].split(",") if len(sys.argv) > 3 else list(EXP) + ["broken"])]
for name in names:
    r = {"problems": []}
    report[name] = r
    t0 = time.time()
    pdf = (D / f"{name}.pdf").read_bytes()
    up = c.post(f"{A}/projects", params={"allow_duplicate": True}, files={"file": (f"{name}.pdf", pdf, "application/pdf")})
    if name == "broken":
        r["upload"] = (up.status_code, up.text[:200])
        if up.status_code == 200:
            r["problems"].append("broken PDF was accepted")
        continue
    if up.status_code != 200:
        r["problems"].append(f"upload failed {up.status_code}: {up.text[:300]}"); continue
    pid = up.json()["project"]["id"]; r["pid"] = pid
    try:
        chs = wait(lambda: c.get(f"{A}/projects/{pid}/chapters").json(), 400, "chapters")
    except TimeoutError:
        wf = c.get(f"{A}/projects/{pid}/workflow").json()
        r["problems"].append("no chapters: " + str([(t["name"], t["status"], t.get("error")) for t in wf["tasks"]])[:500]); continue
    r["t_chapters"] = round(time.time() - t0, 1)
    an = c.get(f"{A}/projects/{pid}").json().get("analysis") or {}
    r["analysis"] = {k: an.get(k) for k in ("page_count", "word_count", "scanned_pages", "ocr_mean_confidence", "running_heads_removed")}
    inc = [x for x in chs if x["include"]]
    r["chapters"] = [(x["title"], x["word_count"], x["kind"]) for x in inc]
    r["excluded"] = [x["title"] for x in chs if not x["include"]]
    exp = EXP[name]
    if exp is None:
        if len(inc) != 1: r["problems"].append(f"expected 1 chapter, got {len(inc)}")
    else:
        got = [norm(x["title"]) for x in inc]
        missing = [e for e in exp if not any(g.startswith(norm(e)) for g in got)]
        if missing: r["problems"].append(f"missing chapters: {missing}")
        extra = [x["title"] for x in inc if not any(norm(x["title"]).startswith(norm(e)) for e in exp)]
        if extra: r["extra_chapters"] = extra
    empty = [x["title"] for x in inc if x["word_count"] < 20 and x["kind"] != "part"]
    if empty: r["problems"].append(f"empty included chapters: {empty}")
    ap = c.post(f"{A}/projects/{pid}/manuscript/approve", json={})
    if ap.status_code != 200:
        r["problems"].append(f"manuscript approve: {ap.text[:300]}"); continue
    try:
        m = wait(lambda: (lambda d: d if d.get("suggestions") else None)(c.get(f"{A}/projects/{pid}/metadata").json()), 120, "metadata")
    except TimeoutError:
        r["problems"].append("no metadata suggestions"); continue
    r["metadata"] = {k: m.get(k) for k in ("title", "subtitle", "author_first", "author_last", "language")}
    r["metadata"]["keywords"] = len(m.get("keywords") or []); r["metadata"]["categories"] = len(m.get("categories") or [])
    r["metadata"]["description_words"] = len((m.get("description") or "").split())
    ma = c.post(f"{A}/projects/{pid}/metadata/approve")
    if ma.status_code != 200:
        r["problems"].append(f"metadata needs typing before approval: {ma.text[:300]}")
        continue
    covers = c.get(f"{A}/projects/{pid}/covers").json()
    if not covers:
        g = c.post(f"{A}/projects/{pid}/covers/generate", json={})
        if g.status_code != 200: r["problems"].append(f"cover: {g.text[:200]}"); continue
    c.post(f"{A}/projects/{pid}/epub/build")
    try:
        qa = wait(lambda: (lambda d: d if d["validation"] and d["build"] and d["validation"]["build_id"] == d["build"]["id"] else None)(
            c.get(f"{A}/projects/{pid}/qa").json()), 300, "QA")
    except TimeoutError:
        wf = c.get(f"{A}/projects/{pid}/workflow").json()
        r["problems"].append("EPUB/QA did not finish: " + str([(t["name"], t["status"], t.get("error")) for t in wf["tasks"]][-3:])); continue
    r["qa_ready"] = qa["ready"]
    if not qa["ready"]:
        v = qa["validation"]
        r["problems"].append("QA not ready: " + json.dumps([i for i in (v.get("issues") or []) if i.get("severity") == "error"])[:600])
    r["t_total"] = round(time.time() - t0, 1)

print(json.dumps(report, indent=1, ensure_ascii=False))
bad = {k: v["problems"] for k, v in report.items() if v["problems"]}
print("\nPROBLEMS:", json.dumps(bad, indent=1, ensure_ascii=False) if bad else "none")
