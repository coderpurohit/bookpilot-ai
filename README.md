# BookPilot AI

**Your PDF. Your Book. Published.**

**Live site:** https://bookpilot-ai-mu.vercel.app (password-protected). The website is the interface; the backend, OCR, EPUBCheck, KDP browser and AI model run on the author's PC, so it works while that PC is live: `scripts\go-live.ps1`, see [docs/DEPLOY.md](docs/DEPLOY.md). When the PC is off, the site says so.

BookPilot AI has two modes:

- **Write a book from my PDF.** The PDF is source material (notes, research, an article, a draft).
  A local AI model plans a short, focused book from it (12k–40k words, the size of *Man's Search for
  Meaning*), you approve the plan, and it writes the book section by section, grounded in your PDF.
- **Write a book from a topic.** No PDF? Type a word, a phrase or a sentence ("Courage", "Starting
  over"). BookPilot turns it into a one-page book brief PDF, and the same writer plans and writes the
  book, with stricter rules: no statistics, studies, quotations or named experts, because there is
  no source to check them against. Best for reflective and self-help books.
- **Publish my manuscript.** The PDF is the finished book.

Either way, BookPilot turns the book into a validated Kindle EPUB3. It then drives the **real Amazon KDP
website** in a visible browser window, signed in to **your own KDP account**, up to an explicit,
typed final approval from you. Everything runs locally on your computer. There are no paid APIs and
no cloud services.

```
Write mode:  PDF ─► extraction + OCR ─► book plan (local AI) ─► your approval ─► written section by section
             ─► originality check ─► (joins below at "your review")
PDF ─► extraction + OCR ─► chapters ─► your review ─► metadata + cover ─► EPUB3 ─► EPUBCheck/QA
   ─► KDP sign-in (you) ─► details ─► upload ─► Kindle preview (you) ─► pricing ─► final approval (you)
   ─► Publish click ─► confirmation recorded ─► Bookshelf status: In review → Live / action required
```

> **Honest status.** Everything up to the EPUB is complete and tested on real PDFs, including
> scanned pages. The KDP automation has been tested end to end against a local mock of the KDP
> flow (`backend/tests/kdp_mock`), not against kdp.amazon.com. The selectors for Amazon's live
> pages could not be verified from the build environment. Your **first real run** therefore
> validates them, and wherever a field can't be filled reliably, BookPilot stops and guides you to
> do that step by hand. It never reports a step as done when it wasn't. See
> [KDP_PUBLISHING_GUIDE.md](KDP_PUBLISHING_GUIDE.md).

---

## Quick start (Windows 11)

Prerequisites. Install these once. `winget` ships with Windows 11.

```powershell
winget install Python.Python.3.12
winget install OpenJS.NodeJS.LTS
winget install EclipseAdoptium.Temurin.21.JRE
winget install UB-Mannheim.TesseractOCR
winget install Ollama.Ollama
```

- Python, Node.js and Java are required.
- Tesseract is needed for OCR of scanned PDFs.
- Ollama is optional and enables local AI.

Close and reopen PowerShell so the new `PATH` is loaded. Then, from the `kindle` folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

```powershell
ollama pull qwen3:14b
```

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

The app opens at **http://127.0.0.1:8000**. The `ollama pull` step is optional and downloads about
2 GB once. Full details and troubleshooting are in [SETUP_GUIDE.md](SETUP_GUIDE.md).

## Writing a book (Write mode)

1. **New book → Write a book from my PDF.** Pick a length (Short read ≈12k words, Standard ≈24k,
   Full short book ≈40k), a tone, the audience, the author name and any instructions.
2. **Writer tab:** BookPilot reads the PDF, measures how fast your computer runs the model, and
   drafts a plan: title, subtitle, central idea, chapters and sections. It shows the real estimate
   ("≈24,000 words · this computer writes ~18 tokens/s → about 41 min"). If that doesn't fit the
   120-minute target, it suggests a shorter length.
3. **Edit and approve the plan.** The model then writes each section (~650 words) in its own call,
   given the plan, summaries of earlier chapters and the most relevant passages of your PDF. Every
   section is saved as it's written; a crash or restart resumes where it stopped.
4. When it's done, BookPilot runs an originality check (flags 12+ word runs copied from the source),
   then automatically builds metadata, a cover and the EPUB, and validates it. Read and edit the book
   in **Manuscript**, click **Approve book & metadata**, then go to **Publish**. The KDP AI-content
   question is pre-set to "Yes" with a description, as Amazon requires.

It writes with Qwen 2.5 1.5B by default (1 GB, fast on an 8 GB laptop). Switch to a 3B model in the Writer tab for better prose (see SETUP_GUIDE.md).

## Using it (Publish mode)

1. **New book**: drop in a PDF you hold the rights to. The 120-minute timer starts.
2. **Analysis**: shows real extraction results (pages, words, OCR confidence, images, tables,
   unreadable pages), next to a PDF preview.
3. **Manuscript**: review the chapters that were found. You can edit text, split, merge,
   include/exclude, see the diff against the original, accept typo suggestions one by one, restore
   earlier versions, and check the TOC. Then **approve**.
4. **Cover & Metadata**: edit or approve the suggested title, description, keywords and categories.
   Design a cover from 6 templates (1600×2560 JPEG) or upload your own.
5. **Production**: build the EPUB3 and download it along with `cover.jpg`. The full version history
   is kept.
6. **Quality**: EPUBCheck 5.3.0 plus BookPilot's integrity checks, an in-app reader preview, and
   "Fix" links for each issue.
7. **Publish**: answer the rights, AI-disclosure, DRM, territory and pricing questions, then press
   **Connect my KDP account**. Sign in yourself in the Chromium window. BookPilot fills each KDP
   page, uploads the files, and pauses for you to inspect KDP's previewer. It saves pricing as a
   draft, then waits for your **final approval**: five acknowledgements plus typing `PUBLISH`.
8. **Timeline**: every stage, task, duration, error, retry and resume action.

## Architecture

| Layer | Technology |
|---|---|
| UI | React 18, TypeScript, Vite, Tailwind CSS (shadcn-style components), Framer Motion, Lucide, PDF.js |
| API | Python FastAPI, WebSockets for live progress, SQLite (WAL) via SQLAlchemy |
| Jobs | Persistent background job runner with checkpoints, retry, resume and restart recovery |
| Documents | PyMuPDF, pdfplumber, Tesseract OCR |
| AI (optional) | Ollama + Qwen 2.5 3B Instruct, always with a rule-based fallback |
| Ebook | EbookLib → EPUB3 (nav, NCX, landmarks, cover, images) |
| Validation | W3C EPUBCheck 5.3.0 (Java), custom integrity checks, optional Kindle Previewer 3 |
| Covers | Pillow (raster) + SVG from the same layout, bundled OFL fonts |
| KDP | Playwright + Chromium, visible window, persistent local profile |

**Agents** (`backend/app/agents/`, `backend/app/kdp/`):

| # | Agent | File | Role |
|---|---|---|---|
| 1 | Document Intelligence | `document_intelligence.py` | Validates the PDF; extracts text with font info, images and tables; detects scanned or garbled pages and OCRs only those; removes running headers; per-page checkpoints |
| 2 | Manuscript Structuring | `structuring.py` | PDF outline → typography → patterns; the LLM may only *classify* headings, never rewrite text; suggestions are verified verbatim |
| 3 | Metadata | `metadata.py` | Title, subtitle, description, 7 keywords, categories, audience; validated against KDP limits |
| 4 | Cover Design | `cover.py` | 6 styles, live preview, KDP size/ratio validation, upload normalization |
| 5 | Ebook Production | `ebook.py` | EPUB3 packaging with Kindle-friendly CSS, a stable identifier, and a content fingerprint |
| 6 | Quality Assurance | `qa.py` | EPUBCheck + structure/link/image/TOC/word-count integrity + Kindle Previewer |
| 7 | KDP Publishing | `kdp/automation.py` | Real-browser workflow with read-back verification, manual hand-offs, final-approval gate and status verification |

The KDP compliance checker (`kdp/compliance.py`) checks weekly title limits, file size, cover specs,
pricing bands, rights, AI disclosure, duplicates and your confirmations before any upload and
before publishing. Its limits come from `kdp/kdp_rules.json`, which cites the KDP Help pages it was
verified against.

## Documentation

- [SETUP_GUIDE.md](SETUP_GUIDE.md): installation on Windows 11 (and macOS/Linux), configuration, Ollama.
- [KDP_PUBLISHING_GUIDE.md](KDP_PUBLISHING_GUIDE.md): connecting your KDP account and the real publishing run.
- [TECHNICAL_DECISIONS.md](TECHNICAL_DECISIONS.md): architecture, agent design, technology choices, cost.
- [LIMITATIONS_AND_TROUBLESHOOTING.md](LIMITATIONS_AND_TROUBLESHOOTING.md): known limits and fixes.

## Repository layout

```
backend/   FastAPI app (app/), agents, KDP automation, tests (pytest + mock-KDP end-to-end)
frontend/  React UI (src/pages = the 9 screens)
scripts/   setup.ps1, start.ps1, dev.ps1 (Windows) and setup.sh (macOS/Linux)
tools/     EPUBCheck (downloaded by setup)
data/      created at runtime: database, projects, logs, KDP browser profile (never commit)
```

## Tests

From `backend/`, with the virtualenv active:

```powershell
python -m pytest tests -q
```

```powershell
python tests\e2e_kdp_mock.py
```

The second command is the full pipeline plus the KDP flow against the local mock (headless). It does
not contact Amazon.

**Manuscript corpus.** Nine original test PDFs cover the layouts real manuscripts use: roman-numeral
chapters with running heads, numbered "1. Introduction" chapters, PDF bookmarks, no headings at all, a
fully scanned book (OCR), Part/Chapter books, plain word titles with a printed contents page, a
228-page book and a broken file. Start BookPilot (`scripts\start.ps1`), then from `backend/`:

```powershell
python tests\corpus\make_corpus.py corpus_out
```

```powershell
python tests\corpus\run_corpus.py corpus_out http://127.0.0.1:8000
```

Each PDF goes upload → chapters → manuscript approval → suggested metadata (approved without typing)
→ cover → EPUB → EPUBCheck, and the run lists any problem it finds.

## Cost

$0 by default. All processing is local. Optional extras are also free: Ollama models and Amazon's
Kindle Previewer 3. Amazon does not charge to publish on KDP. It deducts a delivery fee per sale on
the 70% plan, which the pricing screen shows.
