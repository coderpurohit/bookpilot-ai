# Limitations and troubleshooting

## Known limitations (read these first)

### Amazon KDP

- **The live KDP selectors are unverified.** The automation was built and tested end to end against a
  local mock of KDP's pages. kdp.amazon.com was not reachable from the development environment and
  no KDP account was available there. Expect the first real run to need a few manual hand-offs. The
  field table on the Publish tab shows exactly which fields were *verified*, *mismatch* or
  *manual*. Update `backend/app/kdp/kdp_selectors.json` to make those steps automatic next time.
- **No official API.** Amazon offers no public KDP publishing API, so this is browser automation of
  the regular website. Amazon can change the site at any time. BookPilot detects what it can't
  verify and hands control to you.
- **Security checks are yours.** CAPTCHA, OTP, identity verification and Amazon's own "unusual
  activity" checks must be completed by you in the window. BookPilot doesn't and won't bypass them.
- **Categories are chosen by you** in KDP's category dialog. BookPilot suggests them.
- **Weekly limits.** BookPilot counts titles it created or submitted. Titles you made directly in
  KDP also count toward Amazon's limits, and BookPilot can't see them.
- **Amazon's review** (commonly up to 72 hours) is outside the 120-minute target. Amazon may reject
  the book or ask for changes. BookPilot only reports what your Bookshelf says.
- Only the **Kindle eBook** format is automated. Paperback and hardcover need print-ready PDFs and
  cover wraps, which are out of scope.
- Pricing is entered for **Amazon.com (USD)**. KDP derives other marketplaces from it. To set
  marketplace prices individually, edit them in the KDP window before final approval.

### Documents

- **Complex layouts** (multi-column magazines, heavy footnotes, poetry with precise spacing,
  comics, fixed-layout picture books) are converted to reflowable text and need manual review.
  Fixed-layout EPUB is not generated.
- **Tables** become HTML tables. Very wide tables may be hard to read on small Kindles. Consider
  converting them to images or lists.
- **Footnotes** stay as text where they appear. They aren't converted to linked pop-up notes.
- **Equations** from PDFs come out as text, or as images if embedded as images.
- **OCR** quality depends on scan quality. Pages under 60% confidence are flagged for proofreading.
  Handwriting is not supported.
- **Encrypted or password-protected PDFs** are rejected. Remove the password in the tool that
  created the PDF first.
- **Fonts:** the EPUB deliberately doesn't embed fonts, so readers' Kindle font settings apply.

### AI

- The local 3B model is small: it classifies headings and drafts metadata. It doesn't rewrite
  chapters, and it never applies anything without your click. Its metadata drafts need your editing.
- Without Ollama, the rule-based fallbacks run. They work well on clearly formatted manuscripts.

### Write mode

- The book is written by a small local model. Expect clear, readable prose that needs an editing
  pass, not a polished bestseller. Read every chapter before publishing; you're the author of record.
- **Topic mode has no source.** The model is told not to state facts, figures or quotations, but a
  small model can still slip. Use it for reflective or self-help topics; for medicine, law, history
  or finance, use a PDF of real material instead.
- Grounding reduces but can't eliminate invented details. Check facts, names and figures against
  your source.
- Speed depends on your hardware. On a slow CPU, the 40k-word length won't fit in 120 minutes; the
  plan screen tells you before you start and suggests a shorter length.
- Only use source material you own or have the rights to. The originality check flags long runs
  copied verbatim from the PDF.
- Amazon requires disclosing AI-generated content. BookPilot pre-sets that answer to "Yes"; don't
  change it.

### The 120-minute target

It's a performance goal, not a guarantee. A 300-page scanned book can need 20–40 minutes of OCR on
a laptop CPU. Your reading time, Amazon's processing time and sign-in checks all count, because the
timer never pauses.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `setup.ps1` "running scripts is disabled" | PowerShell execution policy | Run it as shown: `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1` |
| Dashboard: **Tesseract OCR** warning | Not installed or not found | `winget install UB-Mannheim.TesseractOCR`, then restart BookPilot. Or set `BOOKPILOT_TESSERACT_CMD` in `.env` |
| Scanned pages have no text | OCR missing when analysed | Install Tesseract, then Analysis → **Re-run extraction & OCR** |
| Dashboard: **EPUBCheck** warning / QA says "EPUBCheck could not run" | Java missing, or `tools\epubcheck` missing | `winget install EclipseAdoptium.Temurin.21.JRE`, reopen PowerShell, run `setup.ps1` again |
| Dashboard: **Local AI** warning | Ollama not running or model not pulled | `ollama serve` (or start the Ollama app), then `ollama pull qwen2.5:3b-instruct`. Optional; fallbacks work |
| "Browser automation: Chromium not installed" | Playwright browser missing | `backend\.venv\Scripts\python.exe -m playwright install chromium`, or set `BOOKPILOT_KDP_BROWSER_CHANNEL=msedge` |
| KDP window doesn't open | Browser launch failed (see the error on the Publish tab) | As above. Also check that antivirus isn't blocking `chrome.exe` under `%LOCALAPPDATA%\ms-playwright` |
| Stuck on "Awaiting KDP sign-in" after signing in | KDP opened a page BookPilot doesn't recognise as signed-in | Open the Bookshelf in that window (`kdp.amazon.com/en_US/bookshelf`). If it still waits, click **I've signed in** |
| "The KDP browser is busy with another book" | One browser serves one book at a time | Finish or close the other book's session first |
| A KDP field shows *mismatch* / *not_found* | KDP page changed | Fill it in the KDP window and continue. Update `kdp_selectors.json` |
| "Submission NOT confirmed" | No confirmation page detected after Publish | Check your Bookshelf in the window, then click **Check status on KDP Bookshelf**. BookPilot records what KDP shows |
| "Weekly new-title limit" blocks you | Limit reached this week (resets Sunday 00:00 UTC) | Wait for the reset. If Amazon changed the limit, override it with `PUT /api/kdp/rules` |
| "70% plan requires $2.99–$12.99" | Price outside the band | Change the price or choose 35% |
| Manuscript approval reset unexpectedly | Any chapter edit resets approval (by design) | Re-approve after editing |
| QA "build is out of date" | Manuscript, metadata or cover changed after the build | Production → **Rebuild EPUB** |
| A task shows *interrupted* | Server stopped mid-task | Timeline → **Resume** (continues from checkpoint) or **Retry** |
| Port 8000 already in use | Another program, or a second BookPilot | Close it, or set `BOOKPILOT_PORT=8010` in `.env` |
| UI shows "Not Found" at http://127.0.0.1:8000 | UI not built | `cd frontend`, `npm run build`, restart |
| KDP automation breaks after starting the server with `uvicorn --reload` | Reload mode changes the Windows event loop | Start with `scripts\start.ps1` or `python run.py` |

**Logs:** `data\logs\bookpilot.log` (rotating), the Timeline tab's activity log, and screenshots in
`data\projects\<id>\kdp\`.

**Reset a project's KDP connection:** close the browser from the Publish tab and reconnect.
**Sign out of KDP locally:** delete `data\kdp_browser_profile\`.
