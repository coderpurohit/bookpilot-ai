# KDP publishing guide

This guide explains how BookPilot AI publishes through **your real Amazon Kindle Direct Publishing
(KDP) account**: what it automates, what you do yourself, and how to finish manually whenever
automation can't.

> **There is no public KDP publishing API.** BookPilot drives the normal KDP website
> (kdp.amazon.com) in a **visible Chromium window** on your computer, as you would by hand. It does
> not use undocumented APIs, does not bypass sign-in, CAPTCHA, OTP or identity checks, and never
> clicks **Publish** without your explicit final approval.

## 1. Before your first run

**KDP account requirements.** Amazon enforces these, not BookPilot:

- A KDP account at https://kdp.amazon.com (sign in with your Amazon account and accept the KDP terms).
- **Tax interview** completed (Account → Tax information).
- **Payment/bank details** completed (Account → Getting paid).
- Identity verification completed if KDP asks for it.
  KDP may block or hold publishing until these are done. BookPilot asks you to confirm them, but it
  cannot see your account settings.

**Content requirements:**

- You own the copyright or hold publishing rights to the manuscript **and** the cover. Public-domain
  works have extra KDP rules and are limited to the 35% royalty.
- If AI tools *generated* text, images or translations in the book, KDP requires you to disclose it.
  AI-assisted editing of your own text doesn't count. BookPilot's own suggestions are typo-level
  fixes that you accept one by one.
- Don't use a manuscript you don't have rights to, even for a test.

**Your computer:** keep it awake during the run. The KDP window must stay open. You can watch it
and take over at any time.

## 2. Limits BookPilot checks (verified 2026-12-15)

These values live in `backend/app/kdp/kdp_rules.json`, each with its KDP Help source. Amazon can
change them. If it does, edit that file, or override the values without editing code through
`PUT /api/kdp/rules`.

| Rule | Value | Source |
|---|---|---|
| New titles per week (eBook) | **2 created** and **2 submitted**, counted separately per format; resets Sunday 00:00 UTC | [G202172740](https://kdp.amazon.com/en_US/help/topic/G202172740) |
| Manuscript file | up to 650 MB / 8,000 pages | [G200634390](https://kdp.amazon.com/en_US/help/topic/G200634390) |
| eBook cover | JPEG/TIFF, ideal 1600×2560 px (1.6:1), minimum 625×1000, under 50 MB | [G200645690](https://kdp.amazon.com/en_US/help/topic/G200645690) |
| 70% royalty | list price **$2.99–$12.99** (US), effective July 7, 2026 (previously $9.99); in-copyright works only | [G200634560](https://kdp.amazon.com/en_US/help/topic/G200634560) |
| 35% royalty | minimum $0.99 (<3 MB), $1.99 (3–10 MB), $2.99 (>10 MB); maximum $200 | [G200634560](https://kdp.amazon.com/en_US/help/topic/G200634560) |
| Delivery cost (70% plan) | $0.15 per MB (US) | [G200644210](https://kdp.amazon.com/en_US/help/topic/G200644210) |
| Metadata | title + subtitle ≤ 200 chars, description ≤ 4,000 chars, 7 keywords, up to 3 categories | [G201097560](https://kdp.amazon.com/en_US/help/topic/G201097560) |

BookPilot counts only titles it created itself. If you created or submitted eBooks directly in KDP
this week, those count toward Amazon's limit too, and the checklist reminds you of this. If a limit
is reached, BookPilot blocks the action and explains why, rather than letting KDP reject it.

**Duplicate protection.**

- Each BookPilot project can be submitted only once.
- Before creating a new KDP draft, BookPilot searches your Bookshelf for the same title. If it finds
  one, it asks whether to **use the existing draft** or create a new title.

## 3. The run, step by step

Open your book's **Publish** tab. The rail at the top always shows the true state: *Not connected →
Awaiting KDP sign-in → Authenticated → Ready for upload → Uploading → Awaiting preview → Awaiting
final approval → Submitted → Under review → Published*, or *Rejected / Failed*.

### Step 0: Answer the publishing questions

Choose the following:

- Rights.
- AI disclosure.
- DRM (permanent after publishing).
- KDP Select (90-day exclusivity).
- Territories.
- Royalty plan.
- US list price.

The price field shows the valid range for your file size and an estimated royalty. Then tick the
four confirmations. The **Publishing checklist** on the right must have no red items before
automation can start. Each item links to where it can be fixed.

### Step 1: Sign in (you)

Click **Connect my KDP account**. A Chromium window opens at KDP. Sign in **in that window** with
your Amazon email and password, and complete any one-time code, CAPTCHA or identity check. BookPilot
never sees or stores your password. It only detects when the Bookshelf appears.

The browser profile (cookies) is kept in `data\kdp_browser_profile\`, so next time you're usually
still signed in. Delete that folder, or use "forget session", to sign out locally.

### Step 2: Book details (automated, then you)

Click **Start KDP automation**. BookPilot opens **Create → Kindle eBook** and fills in the
following:

- Language.
- Title and subtitle.
- Series.
- Edition.
- Author.
- Contributors.
- Description.
- Publishing-rights choice.
- Adult-content flag.
- The 7 keywords.

It reads every field back. The Publish tab then shows a table of each field as *verified*,
*mismatch* or *manual*.

**Description** is typed into KDP's editor with real key presses, because KDP ignores text that a
script inserts into the box (its "remaining characters" counter stays at 4000 and saving fails with
"Enter a description"). BookPilot checks KDP's counter, not just what the box shows.

**Categories** are chosen in KDP's category picker: BookPilot opens it, walks each suggested path
(e.g. *Self-Help › Personal Transformation*) through its menus and checkboxes (including Amazon's hidden dropdowns, waiting for each level to
finish loading), saves, and checks
that the page shows them. If KDP's picker doesn't match (it changes often), BookPilot says so and
you pick them yourself.

When every field is verified, BookPilot clicks *Save and Continue* itself and moves straight on.
It only stops when something needs you.

### Step 3: Manuscript and cover (automated)

- Answers the DRM question.
- Uploads the validated EPUB and the selected `cover.jpg`.
- Answers the AI-content questions, including the follow-ups (how much of the texts, images and
  translations is AI-generated, and which tool), from the answers in the Publishing Centre. Writer
  mode fills these in for you; each answer is matched to its own question by wording, and anything
  ambiguous is left for you.
- Waits for KDP to finish processing, up to 30 minutes by default.
- Reads KDP's conversion messages.
- KDP's legal box *"I confirm that my answers are accurate"* is the one thing on this page that is
  yours to state. BookPilot stops with an **Approve — my answers are accurate** button: one click
  and BookPilot ticks it and carries on. (You can also pre-approve it in the Publishing Centre so
  it never stops here.)

If KDP reports a problem, you see its exact message with a screenshot.

### Step 4: Kindle preview (you)

Open **Launch Previewer** in the KDP window and page through the book on the device types you care
about. If something is wrong, fix it in BookPilot's Studio, rebuild, and re-upload. Otherwise click
**I inspected the preview, continue**.

### Step 5: Rights and pricing (automated, saved as draft)

BookPilot completes the following on the pricing page:

- KDP Select.
- Territories.
- Royalty plan.
- US list price.

Then it clicks **Save as Draft**. It does **not** publish. The state becomes *Awaiting your final
approval*.

### Step 6: Final approval (you)

Click **Review & approve final submission**. Check the summary, tick all five acknowledgements and
type `PUBLISH`. Only now does BookPilot:

1. Re-run the compliance checks and re-read the price in KDP. It stops if anything differs from what
   you approved.
2. Click **Publish Your Kindle eBook**.
3. Wait for KDP's confirmation page and save its text and a screenshot as evidence.

If no confirmation appears, the state stays unconfirmed, and you're told to check your Bookshelf.
BookPilot never assumes success.

### Step 7: Status after submission

**Submitted** means KDP accepted the submission. Amazon then reviews the book, commonly within
**72 hours**. That review is outside the 120-minute target, and Amazon alone decides the outcome.

Click **Check status on KDP Bookshelf** at any time. BookPilot reads your Bookshelf row for the
title and maps it as follows:

| Bookshelf shows | BookPilot state |
|---|---|
| In review / Publishing | Under review |
| Live | Published (Live), with the ASIN if shown |
| Action required / Blocked | Rejected / action required: read Amazon's message in KDP |
| Draft | Not submitted (no change) |

A book is shown as **Published** only when KDP says *Live*.

## 4. When automation can't do a step

Amazon changes its pages without notice. BookPilot handles this conservatively:

- Every field is verified after filling. A field it can't find or verify is listed as *mismatch* or
  *manual*, and you fill it in the KDP window.
- If a page doesn't behave as expected, the Publish tab shows **Your action needed in the KDP
  window**. You get numbered instructions, a screenshot, an **I've done this, continue** button and,
  where it makes sense, **Retry automatically**.
- You can always finish **entirely by hand**. Download the EPUB and `cover.jpg` from the Production
  tab and follow KDP's own screens. After you publish manually, click **Check status on KDP
  Bookshelf**. BookPilot detects that the title was submitted and records it.
- Steps completed by you are labelled *completed by you* in the workflow list, not as automated.

The page selectors live in `backend/app/kdp/kdp_selectors.json`. Each field lists several selectors
plus a visible-label fallback. If KDP renames something, you can update this JSON without touching
code. To point to a different copy, set `BOOKPILOT_KDP_SELECTORS`.

## 5. Interruptions and recovery

- **Closed the KDP window or lost connection:** click *Reconnect*. Steps already completed in KDP
  are remembered, using the saved draft ID, so BookPilot continues from the next step.
- **Server restarted:** browser-dependent states return to *Not connected*. Reconnect and continue,
  and your KDP draft is reused, not duplicated. Submission is never repeated once recorded.
- **Something failed:** the Timeline tab shows the error and offers **Retry** or **Resume**.

## 6. Evidence and records

For every project BookPilot stores the following:

- The KDP draft ID.
- Step timestamps.
- Your confirmations, with timestamps.
- Your final approval time.
- The submission time.
- The confirmation text.
- The ASIN when live.
- Screenshots of each KDP step, in `data\projects\<id>\kdp\`.

All of this is shown under **Evidence from KDP** on the Publish tab.

## 7. First real run checklist

- [ ] Use a manuscript you own, ideally a short one, for your first real test.
- [ ] Complete the KDP account's tax and payment sections first.
- [ ] Run `scripts\start.ps1`. Check that the dashboard toolchain shows Tesseract, EPUBCheck and
      browser automation as available.
- [ ] Go through Analysis → Manuscript → Cover & Metadata → Production → Quality until it shows
      **Ready for KDP**.
- [ ] On Publish, answer the questions, connect, sign in, and follow the hand-offs.
- [ ] Watch the field table on the details step. Any *mismatch* or *manual* entry shows a selector
      that needs updating for today's KDP site. Fill it by hand and continue.
- [ ] Inspect the Kindle preview yourself.
- [ ] Approve, submit, and check the Bookshelf status over the next days.
