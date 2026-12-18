# Technical decisions

## Goals that shaped the design

1. **Real outcomes, no simulation.** Every status shown must come from real work: real progress
   counts, real validator output, real KDP pages. Nothing is marked done on assumption.
2. **The author stays in control.** Their account, their sign-in, their approval for every
   irreversible step.
3. **Runs on one Windows 11 PC for $0.** No paid APIs, no cloud, no containers needed.
4. **Recoverable.** Long jobs and a long browser session survive crashes, restarts and closed windows.

## Architecture

```
┌──────────── Browser (React UI) ────────────┐        ┌──── Visible Chromium (Playwright) ────┐
│ 9 screens · live timer · PDF.js preview    │        │ kdp.amazon.com — user signs in here   │
└──────────────┬──────────────▲──────────────┘        └───────────────▲───────────────────────┘
          REST │              │ WebSocket events                       │ dedicated thread
┌──────────────▼──────────────┴─────────────────────────────────────────┴───────────────────────┐
│ FastAPI (127.0.0.1:8000)                                                                       │
│  routers/   projects · manuscript · design · production · kdp · workflow · system             │
│  jobs.py    persistent job runner (thread pool) → WorkflowTask rows + checkpoints             │
│  agents/    document_intelligence · structuring · metadata · cover · ebook · qa · llm         │
│  kdp/       automation (agent thread) · compliance · rules · service (state machine)          │
│  events.py  in-process event bus → WebSockets                                                 │
├────────────────────────────────────────────────────────────────────────────────────────────────┤
│ SQLite (WAL): projects, chapters, revisions, metadata, covers, builds, validations,           │
│               tasks, activity, KDP submissions & evidence      Files: data/projects/<id>/…     │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
   External local tools: Tesseract · Java + EPUBCheck · Ollama (optional) · Kindle Previewer (optional)
```

**One process, no broker.** A Celery/Redis stack would add two services to install on Windows for no
benefit at single-user scale. Instead, `jobs.py` runs jobs on a thread pool, and every job is a
`WorkflowTask` row with status, progress, attempts, error and a JSON checkpoint. On startup, any task
still marked running is set to *interrupted*, and the UI offers **Resume** (from the checkpoint) or
**Retry** (from scratch). Duplicate submissions of the same running job are de-duplicated.

**Why not serverless?** Extraction, OCR, EPUBCheck and a browser session that lasts tens of minutes
don't fit function time limits. The browser also has to be visible on the author's machine.

**SQLite + files.** The database holds structured state and *references*. PDFs, images, covers,
EPUBs, reports and screenshots live under `data/projects/<id>/`. Writes go through
`write_json_atomic`, and per-page extraction results are separate files, so a crash loses at most
the page being processed.

## Agents

| Agent | Key decisions |
|---|---|
| **Document Intelligence** | PyMuPDF `dict` extraction keeps font size, weight and italics, which the structuring stage needs. A page is OCR'd only if it has too little text, mostly image area, or garbled text (high replacement-character ratio). OCR is done at 300 dpi, with confidence recorded per page. pdfplumber handles tables, only on pages with ruling lines, because it's slow. Running headers and footers are found by frequency across pages and removed. Images are de-duplicated by hash, and small repeated decorations are dropped. Each page is checkpointed. |
| **Structuring** | Order of evidence: PDF outline → font-size tiers → patterns (`Chapter 7`, `Part II`, `Prologue`…). Title-page tiers are filtered out. Paragraphs split by page breaks are rejoined. The LLM may only *classify* candidate headings and never overrides an explicit "Chapter N". It never generates or rewrites text. Typo suggestions (AI or rule-based) are kept only if their "original" occurs verbatim and the change is small. They're never auto-applied. |
| **Metadata** | Rule-based: title from the PDF info/title page; description from the opening paragraphs; keywords by frequency with stop-word and morphology filters; categories from a keyword→category hint map. With Ollama, the prompt is grounded in chapter excerpts and asks for JSON (`format: json`), and the output is validated against KDP limits. Everything is editable and nothing counts until the user approves. |
| **Cover** | One layout engine produces draw operations rendered two ways: **Pillow** gives the authoritative 1600×2560 JPEG KDP receives, and **SVG** gives an editable vector copy. Fonts are bundled OFL variable fonts, so output is identical on every machine. Text is auto-fitted (wrapping plus shrink-to-fit with a height cap), and a thumbnail legibility check warns when the title would be unreadable at store size. |
| **Ebook** | EbookLib EPUB3 with nav, NCX (for older readers), landmarks, a scaled cover page, title and copyright pages, and H2 sub-entries in the TOC. Chapter XHTML goes through an allow-list sanitiser. The CSS is deliberately minimal and relative: no fixed fonts or widths, so Kindle's own typography settings work. The identifier is `uuid5(project)`, so rebuilds don't look like new books. A content fingerprint (chapters + metadata + cover) tells the UI whether a build is stale. |
| **QA** | EPUBCheck is the arbiter of validity. **"Ready" requires EPUBCheck to have actually run with 0 errors**, so a missing Java does not count as a pass. Custom checks catch what EPUBCheck can't: missing or extra chapters versus the approved manuscript, word-count drift, empty pages, broken internal anchors, missing images, TOC coverage, metadata completeness and cover specs. Kindle Previewer 3 runs too when installed. |
| **KDP Publishing** | See below. |

## KDP automation design

- **Playwright, headed, persistent profile.** The user signs in themselves. Cookies persist locally
  so later runs skip sign-in. Headless mode is only for the automated mock test.
- **Dedicated thread + command queue.** Playwright's sync API isn't thread-safe. One agent thread
  owns the browser, and API calls enqueue commands (`connect`, `continue`, `manual_done`,
  `publish`, `check_status`, `close`). On Windows the thread uses the Proactor event loop, which
  subprocess-based browser launch requires.
- **State machine with checkpoints.** `KdpSubmission` stores the state (12 states), per-step
  status/time, the KDP draft ID and evidence. Reconnecting resumes at the first unfinished step and
  reuses the draft. `submitted_at` makes resubmission impossible.
- **Selectors are data.** `kdp_selectors.json` holds several selectors per field plus label
  fallbacks. Every fill is **read back and verified**. Anything that can't be verified becomes a
  `ManualStep` hand-off with instructions and a screenshot, never a silent skip.
- **Two human gates.** (1) Preview approval after upload. (2) Final approval through a separate
  endpoint that requires the exact phrase `PUBLISH`, five acknowledgements and a fresh compliance
  pass. The automation's `publish` handler refuses to run without a recorded final approval, and
  re-checks the price in KDP against what was approved.
- **Truth from KDP.** "Submitted" is recorded only when KDP's confirmation page is detected.
  "Under review", "Published" and "Rejected" come from reading the Bookshelf row. Publishing done
  manually by the user is detected the same way.
- **URL reads.** The current URL is read with `location.href` in the page, not Playwright's cached
  `page.url`. The cached value goes stale while the user navigates on their own, for example during
  sign-in, and would have broken authentication detection.

## The 120-minute timer

The timer starts at upload (the project's `created_at`). It stops only when a submission is confirmed
(`submitted_at`). It is never paused, so the user's reading and sign-in time count. The 13 stages and
their estimates are in `workflow.py` and total 120 minutes. A stage's completion is **derived from
data**, for example "manuscript approved" or "EPUB current and validated", not from a manually
ticked list. So the timeline can't drift from reality.

## Frontend

React + TypeScript + Vite and Tailwind. The components are shadcn-style primitives, written in the
repo rather than generated. Framer Motion is used sparingly. PDF.js renders the uploaded PDF and the
analysis page previews. Live updates arrive over WebSockets per project. Each task progress event
carries real `current/total` counts, and when no total is known the bar is indeterminate, not an
invented percentage. In production FastAPI serves the built UI, so users run one process on one port.

Visual direction: a dark navy base, emerald accents and gold for "awaiting you" moments. Fraunces
(editorial serif) for headings and Inter for UI text, both bundled locally.

## Writer mode: how a small local model writes a coherent book

A 3B–7B model can't write 25,000 coherent words in one prompt: its context window is ~8k tokens and
quality collapses on long outputs. So the book is written the way a person outlines and drafts:

1. **Plan once** (JSON): title, subtitle, premise, 8–12 chapters × 2–4 sections, from a digest of the
   PDF. The user edits and approves it; nothing is written before approval.
2. **Write one section per call** (~650 words, ~900 tokens out). Each prompt carries only what that
   section needs: the plan, short summaries of earlier chapters, and the top source passages for the
   section chosen by a small TF-IDF retriever (no embedding model, no vector DB). Prompt + output stay
   well inside 8k tokens, so a 3B model on a CPU stays on topic.
3. **Grounding rules** in the system prompt: use only facts, names and figures from the passages, no
   invented statistics or quotes. Afterwards a 12-gram check flags passages copied verbatim.
4. **Checkpoint per section** as a JSON file. A crash loses at most one section; changing the plan
   invalidates only what no longer matches.
5. **Measure, don't guess.** A short benchmark gives this machine's real tokens/s, so the estimate
   shown before approval is honest, and a shorter length is suggested when the 120-minute budget
   won't fit.

**Topic mode** reuses the same pipeline. The topic is rendered into a one-page brief PDF (PyMuPDF),
so the input is still a PDF, it's stored read-only like any upload, and analysis, the timer and
recovery work unchanged. Only the prompts differ: without a source to ground facts, the planner and
writer are told to build on reflection and practical insight and never to state statistics,
studies, quotations or named people. The UI says so on the plan screen.

Why not a paid API (GPT-4/Claude)? It would write faster and better, but it costs per book, sends
the user's material to a third party, and the brief favours cost efficiency. The design keeps that
door open: the model is one setting (`BOOKPILOT_WRITER_MODEL`), and any Ollama model works.

**Why a 1.5B model by default:** the brief rewards cost and resource efficiency, and the target
machine is an ordinary 8 GB laptop. Qwen 2.5 1.5B is ~1 GB, runs about twice as fast as 3B on a CPU,
and the section-by-section design (short prompts, retrieved source passages, summaries) is what keeps
it coherent. The model stays loaded between calls (`keep_alive`), so there is no reload cost per
section. Users who want better prose switch to a 3B model with one click.

**Time budget (measured on CPU):** a 3B model writes ~10–25 tokens/s on a laptop CPU and 40–100 on a
GPU. A 24k-word book is ~33k tokens → ~25–55 minutes on CPU, ~6–14 minutes on GPU, leaving the
rest of the 120 minutes for review, EPUB, QA and KDP.

## Why local AI (and why it's optional)

- **Cost:** no per-token fees. Ollama + Qwen 2.5 3B runs on a typical laptop CPU, faster with a GPU.
- **Privacy:** unpublished manuscripts never leave the machine.
- **Scope control:** the model's role is narrow (classify headings, suggest typo fixes, draft
  metadata) and every output is verified or user-approved. A small model is enough, and a wrong
  suggestion is cheap to reject.
- **Writer mode is the exception:** writing a book needs a model, so Write mode requires Ollama and
  says so clearly when it's missing. Publish mode never does.
- **Fallbacks:** each AI feature has a rule-based path, so the app is fully functional without
  Ollama. The UI always labels the source ("local AI" or "rule-based").

## Cost and resource summary

| Item | Cost | Notes |
|---|---|---|
| BookPilot + all libraries | $0 | Open-source (MIT/BSD/Apache/AGPL for PyMuPDF; see below) |
| Tesseract, EPUBCheck, Chromium, Ollama, Qwen 2.5 | $0 | Local |
| Kindle Previewer 3 | $0 | Optional Amazon download |
| KDP publishing | $0 upfront | Amazon deducts a delivery fee per sale on the 70% plan ($0.15/MB US) |
| Disk | ~1.5 GB tools + ~2 GB model + projects | |
| RAM | ~0.5 GB app, +~3 GB with Ollama loaded | |

**Licensing note:** PyMuPDF is AGPL-3.0 (or commercial). Running BookPilot locally for your own
books is fine. If you distribute it as a hosted service, review the AGPL obligations, or swap in a
commercially licensed PyMuPDF.

## Testing

- `pytest`: 27 tests across extraction (including OCR of a scanned page), structuring, suggestions
  safety, metadata validation, covers, EPUB build + EPUBCheck, QA, compliance rules (limits, price
  bands, duplicates), job checkpoints and restart recovery, and state-machine recovery.
- `tests/e2e_kdp_mock.py`: a full run with a real browser against a **mock** KDP (a local FastAPI
  app that mimics the sign-in, details, content, pricing and bookshelf pages, and checks the uploaded
  file signatures). It verifies:
  - sign-in detection;
  - field read-back;
  - real EPUB and JPEG uploads;
  - that Publish is impossible before approval;
  - wrong phrase or missing acknowledgements being rejected;
  - confirmation recording;
  - *In review* → *Live* mapping;
  - duplicate prevention;
  - that the timer stops on submission.
- UI walk-throughs with Playwright, using screenshots of every screen and the publish flow against
  the mock.
