"""MOCK KDP WEBSITE — TEST FIXTURE ONLY.

A tiny local imitation of the KDP pages BookPilot automates, built so the
browser-automation *mechanics* (sign-in detection, fill + read-back, real file
uploads, manual hand-offs, final approval gate, bookshelf status) can be tested
without touching Amazon. It is NOT Amazon's site and passing against it says
nothing about whether KDP's live markup still matches kdp_selectors.json.

Run:  python tests/kdp_mock/server.py   (listens on 127.0.0.1:8765)
"""
from __future__ import annotations

import html
import io
import json
import secrets
import zipfile

import uvicorn
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

app = FastAPI()
STATE = {"login_approved": False, "books": {}, "uploads": [], "published": []}
BASE = "/en_US"


def page(title: str, body: str, refresh: bool = False) -> HTMLResponse:
    meta = '<meta http-equiv="refresh" content="1">' if refresh else ""
    return HTMLResponse(f"<!doctype html><html><head><title>{title}</title>{meta}</head><body>"
                        f"<h1>MOCK KDP (test fixture)</h1>{body}</body></html>")


def authed(request: Request) -> bool:
    return request.cookies.get("mock_session") == "ok"


@app.get("/test/approve-login")
def approve_login():
    STATE["login_approved"] = True
    return {"ok": True}


@app.get("/test/details-fail-once")
def details_fail_once():
    STATE["details_fail_once"] = True
    return JSONResponse({"ok": True})


@app.get("/test/state")
def state():
    return JSONResponse({k: v for k, v in STATE.items()})


@app.get("/ap/signin")
def signin(request: Request):
    if STATE["login_approved"]:
        r = RedirectResponse(f"{BASE}/bookshelf", 302)
        r.set_cookie("mock_session", "ok")
        return r
    return page("Sign-In", "<p>Sign in (simulated user action via /test/approve-login)</p>", refresh=True)


@app.get(f"{BASE}/bookshelf")
def bookshelf(request: Request):
    if not authed(request):
        return RedirectResponse("/ap/signin", 302)
    rows = "".join(
        f'<tr id="row-{d}"><td>{html.escape(b["title"])}</td><td>{b["status"]}</td>'
        f'<td>{"ASIN: " + b["asin"] if b.get("asin") else ""}</td>'
        f'<td><a href="{BASE}/title-setup/kindle/{d}/details">Edit</a></td></tr>'
        for d, b in STATE["books"].items())
    return page("Bookshelf", f'<h2>Bookshelf</h2><input id="podbookshelftable-search-input" type="search">'
                             f"<table>{rows}</table>")


DETAILS = """
<script>
/* Like KDP's CKEditor 4: the form only gets text the editor registered (setData or real typing).
   Writing into the iframe's DOM from a script leaves the editor's data empty. */
window.CKEDITOR = {instances: {editor1: {
  _model: '',
  body() { return document.querySelector('.cke_wysiwyg_frame').contentDocument.body; },
  setData(h) { this.body().innerHTML = h; },  /* live KDP: shown, but its counter/form never see it */
  getData() { return this._model; },
  updateElement() { document.getElementById('data-description').value = this._model; },
  fire(e) { if (e === 'change') { this._model = this.body().innerHTML;
    document.getElementById('desc-count').textContent = 4000 - this._model.replace(/<[^>]+>/g, '').length; } }
}}};
function hookEditor(f) { f.contentDocument.body.addEventListener('input', (e) => {
  if (e.isTrusted) CKEDITOR.instances.editor1.fire('change'); }); }
</script>
<form method="post" id="f" onsubmit="document.getElementById('data-description').value=CKEDITOR.instances.editor1._model">
<label for="data-language-native">Language</label>
<select id="data-language-native" name="language"><option>German</option><option>English</option></select>
<label for="data-title">Book Title</label><input id="data-title" name="title">
<label for="data-subtitle">Subtitle</label><input id="data-subtitle" name="subtitle">
<input id="data-primary-author-first-name" name="first"><input id="data-primary-author-last-name" name="last">
<iframe class="cke_wysiwyg_frame" onload="hookEditor(this)" srcdoc="<html><body contenteditable='true'></body></html>"></iframe>
<div class="counter"><span id="desc-count">4000</span><br>remaining characters</div>
<textarea id="data-description" name="description" style="display:none"></textarea>
<input type="radio" id="non-public-domain" name="pd" value="false"><input type="radio" id="public-domain" name="pd" value="true">
<fieldset><legend>Primary audience</legend>
<p>Sexually explicit images or title: does the book's cover or interior contain sexually explicit images?</p>
<label><input type="radio" name="audienceQ1" value="yes"> Yes</label>
<label><input type="radio" name="audienceQ1" value="no"> No</label></fieldset>
""" + "".join(f'<input id="data-keywords-{i}" name="kw{i}">' for i in range(7)) + """
<!-- Categories: modelled on live KDP (page maps of 2026-12-18). Before a category is chosen the picker already
     lists "Classics" and "General" under "Kindle Books"; names the AI likes ("Personal Growth") do not exist;
     every further category needs "Add another category"; saved ones are listed as "Kindle Books › A › B". -->
<div id="current-cats"></div>
<button type="button" id="categories-modal-button" onclick="openCats()">Choose categories</button>
<input type="hidden" name="categories" id="cats-field">
<div id="catdlg" role="dialog" style="display:none"><h4>Categories</h4>
<p>Select categories and subcategories in the drop-down menus below to find up to 3 category placements.</p>
<div id="cat-blocks"></div>
<button type="button" onclick="addBlock()">Add another category</button>
<div id="cat-count"></div>
<button type="button" onclick="closeCats()">Cancel</button>
<button type="button" onclick="saveCats()">Save categories</button></div>
<script>
const TREE = {"Literature & Fiction": {"": ["General", "Literary Fiction", "Short Stories"]},
  "Self-Help": {"": ["Anxieties & Phobias", "Emotions", "General", "Motivational", "Personal Transformation", "Stress Management"],
                "Compulsive Behavior": ["General", "Obsessive Compulsive Disorder (OCD)"]},
  "Health, Fitness & Dieting": {"": ["General", "Reference"], "Mental Health": ["Emotions", "General"]},
  "Nonfiction": {"": ["General"]}, "Travel": {"": ["General"]}};
let blocks = [], uid = 0;
const opt = (names) => '<option value="">Select one</option>' + names.map((n) => '<option>' + n.replace('&', '&amp;') + '</option>').join('');
const nPicked = () => blocks.reduce((n, b) => n + b.picked.size, 0);
const count = () => { document.getElementById('cat-count').textContent = nPicked() + ' out of 3 category placements selected'; };
function openCats() { blocks = []; document.getElementById('cat-blocks').innerHTML = '';
  document.getElementById('catdlg').style.display = 'block'; addBlock(); }
function closeCats() { document.getElementById('catdlg').style.display = 'none'; }
function addBlock() { const b = {top: '', sub: '', picked: new Set(), el: document.createElement('div')}; blocks.push(b);
  b.el.innerHTML = '<label>Category</label><select name="react-aui-' + (uid++) + '" class="a-native-dropdown">' +
    opt(Object.keys(TREE)) + '</select><div class="sub"></div><div class="place"></div>';
  document.getElementById('cat-blocks').appendChild(b.el);
  b.el.querySelector('select').onchange = (e) => { b.top = e.target.value; b.sub = ''; b.picked.clear(); later(b, true); };
  draw(b, ['Classics', 'General'], 'x'); count(); }
function later(b, newTop) { b.el.querySelector('.place').textContent = 'Loading…'; setTimeout(() => {
  const subs = Object.keys(TREE[b.top]).filter(Boolean), s = b.el.querySelector('.sub');
  if (newTop) { s.innerHTML = subs.length ? '<label>Subcategory</label><select class="a-native-dropdown">' + opt(subs) + '</select>' : '';
    if (subs.length) s.querySelector('select').onchange = (e) => { b.sub = e.target.value; b.picked.clear(); later(b, false); }; }
  draw(b, TREE[b.top][b.sub], b.top + b.sub); count(); }, 700); }
function draw(b, names, key) { const d = b.el.querySelector('.place'); d.innerHTML = '';
  for (const n of names) { const l = document.createElement('label');
    l.innerHTML = '<input type="checkbox" class="checkbox-' + key.replace(/[^A-Za-z0-9]/g, '') + '"> <span></span>';
    l.querySelector('span').textContent = n; const cb = l.querySelector('input');
    cb.onchange = () => { if (cb.checked && nPicked() >= 3) { cb.checked = false; return; }
      const p = [b.top || 'Kindle Books', b.sub, n].filter(Boolean).join(' > ');
      cb.checked ? b.picked.add(p) : b.picked.delete(p); count(); };
    d.appendChild(l); } }
function saveCats() { showCats(blocks.flatMap((b) => [...b.picked])); closeCats(); }
function showCats(list) { document.getElementById('cats-field').value = list.join(' | ');
  document.getElementById('current-cats').innerHTML = list.length ? "<b>Your title's current categories</b>" + list.map((p) => {
    const a = p.replace(/&/g, '&amp;').split(' > '), last = a.pop();
    return '<div><span>Kindle Books › ' + a.map((x) => x + ' › ').join('') + '</span><a href="#">' + last + '</a> ↗</div>'; }).join('') : '';
  document.getElementById('categories-modal-button').textContent = list.length ? 'Edit categories' : 'Choose categories'; }
</script>
<button type="submit" id="save-and-continue-announce">Save and Continue</button>
</form>"""


@app.get(BASE + "/title-setup/kindle/{doc}/details")
def details(doc: str, request: Request):
    if not authed(request):
        return RedirectResponse("/ap/signin", 302)
    return page("Kindle eBook Details", DETAILS)


@app.post(BASE + "/title-setup/kindle/{doc}/details")
async def details_post(doc: str, request: Request):
    form = await request.form()
    missing = [k for k in ("title", "last", "description", "categories") if not (form.get(k) or "").strip()]
    if form.get("audienceQ1") != "no":
        missing.append("primary audience")
    if STATE.pop("details_fail_once", None) and not missing:
        # Like live KDP losing the description: the page comes back with every other answer kept,
        # the description box empty and an inline error under it.
        keep = {k: v for k, v in form.items() if k != "description"}
        refill = ("<script>const KEEP = " + json.dumps(keep) + ";"
                  "for (const [k, v] of Object.entries(KEEP)) { for (const el of document.getElementsByName(k)) {"
                  " if (el.type === 'radio') el.checked = (el.value === v); else el.value = v; } }"
                  "showCats((KEEP.categories || '').split(' | ').filter(Boolean));</script>")
        body = DETAILS.replace('<textarea id="data-description"', '<div class="a-alert-inline-error" role="alert">'
                               'Enter a description.</div><textarea id="data-description"') + refill
        return page("Kindle eBook Details", body)
    if missing or form.get("pd") is None:
        return page("Kindle eBook Details", f'<div class="a-alert-error">Missing: {", ".join(missing) or "rights"}'
                                            f"</div>{DETAILS}")
    if doc == "new":
        doc = "A" + secrets.token_hex(5).upper()
    STATE["books"][doc] = {"title": form["title"], "status": "Draft", "details": dict(form)}
    return RedirectResponse(f"{BASE}/title-setup/kindle/{doc}/content", 303)


CONTENT = """
<form method="post" id="cf">
<fieldset><legend>Digital Rights Management (DRM)</legend>
<label><input type="radio" name="q_rights_mgmt" value="y"> Yes, apply Digital Rights Management</label>
<label><input type="radio" name="q_rights_mgmt" value="n"> No, do not apply Digital Rights Management</label></fieldset>
<div id="ms"></div><input type="file" id="data-assets-interior-file-upload-AjaxInput">
<a href="#" id="upl">Upload a cover you already have</a>
<div id="cv"></div><input type="file" id="data-assets-cover-file-upload-AjaxInput">
<!-- Modelled on live KDP: Yes/No are accordion rows (<div role="radio">), not <input type="radio">; the follow-up
     dropdowns exist from the start but stay hidden until "Yes" opens its row. -->
<div class="section"><h2>AI-Generated Content</h2>
<p>Amazon is collecting information about the use of Artificial Intelligence (AI) tools in creating content.</p>
<p>Did you use AI tools in creating texts, images, and/or translations in your book?</p>
<input type="hidden" name="ai_answer" id="ai-answer">
<div class="a-box-group a-accordion">
<div class="a-box"><div role="radio" aria-checked="false" tabindex="0" class="a-accordion-row-a11y" id="ai-row-y">
<a class="a-accordion-row a-declarative" onclick="aiPick('y')"><i class="a-icon a-accordion-radio a-icon-radio-inactive"></i><h5>Yes</h5></a></div>
<div class="a-accordion-inner" id="ai-more" style="display:none">
<div class="ai-q"><h4>Texts</h4><select id="generative-ai-questionnaire-text" name="ai_text" class="a-native-dropdown" onchange="aiTool(this)"><option value="">Select</option>
<option>None</option><option>Some sections, with minimal or no editing</option><option>Some sections, with extensive editing</option><option>Entire work, with minimal or no editing</option><option>Entire work, with extensive editing</option></select>
<label style="display:none">Which tool(s) did you use? <input type="text" name="ai_text_tool"></label></div>
<div class="ai-q"><h4>Images</h4><select id="generative-ai-questionnaire-images" name="ai_img" class="a-native-dropdown" onchange="aiTool(this)"><option value="">Select</option>
<option>None</option><option>Some sections, with minimal or no editing</option><option>Some sections, with extensive editing</option><option>Entire work, with minimal or no editing</option><option>Entire work, with extensive editing</option></select>
<label style="display:none">Which tool(s) did you use? <input type="text" name="ai_img_tool"></label></div>
<div class="ai-q"><h4>Translations</h4><select id="generative-ai-questionnaire-translations" name="ai_tr" class="a-native-dropdown" onchange="aiTool(this)"><option value="">Select</option>
<option>None</option><option>Some sections, with minimal or no editing</option><option>Some sections, with extensive editing</option><option>Entire work, with minimal or no editing</option><option>Entire work, with extensive editing</option></select>
<label style="display:none">Which tool(s) did you use? <input type="text" name="ai_tr_tool"></label></div>
</div></div>
<div class="a-box"><div role="radio" aria-checked="false" tabindex="0" class="a-accordion-row-a11y" id="ai-row-n">
<a class="a-accordion-row a-declarative" onclick="aiPick('n')"><i class="a-icon a-accordion-radio a-icon-radio-inactive"></i><h5>No</h5></a></div></div>
</div></div>
<script>
function aiPick(v) { document.getElementById('ai-answer').value = v;
  for (const k of ['y', 'n']) document.getElementById('ai-row-' + k).setAttribute('aria-checked', String(k === v));
  setTimeout(() => { document.getElementById('ai-more').style.display = v === 'y' ? 'block' : 'none'; }, 300); }
function aiTool(s) { s.parentElement.querySelector('label').style.display = s.value && s.value !== 'None' ? 'block' : 'none'; }
function toggleAttest() { const b = document.getElementById('attest-box'), on = b.getAttribute('aria-checked') !== 'true';
  b.setAttribute('aria-checked', String(on)); document.getElementById('answers-ok').value = on ? 'on' : ''; }
</script>
<div id="attest" style="display:none"><input type="hidden" name="answers_ok" id="answers-ok">
<p>It looks like you've uploaded a new manuscript or book cover.</p>
<div role="checkbox" aria-checked="false" tabindex="0" id="attest-box" onclick="toggleAttest()"
 aria-label="By clicking this, I confirm that my answers are accurate">☐</div></div>
<button id="print-preview-noconfirm-announce" type="button">Launch Previewer</button>
<button id="save-announce" type="button">Save as Draft</button>
<button id="save-and-continue-announce" type="submit">Save and Continue</button>
</form>
<script>
async function up(input, kind, out, okText) {
  input.addEventListener('change', async () => {
    out.textContent = 'Processing your file...';
    const fd = new FormData(); fd.append('file', input.files[0]); fd.append('kind', kind);
    const r = await fetch('/mock-upload', {method: 'POST', body: fd}); const j = await r.json();
    setTimeout(() => { if (j.ok) { out.textContent = okText.replace('NAME', j.name);
                                   document.getElementById('attest').style.display = 'block'; }
                       else { out.innerHTML = '<div class="a-alert-error">' + j.error + '</div>'; } }, 1500);
  });
}
up(document.getElementById('data-assets-interior-file-upload-AjaxInput'), 'manuscript', document.getElementById('ms'), 'Manuscript "NAME" uploaded successfully!');
up(document.getElementById('data-assets-cover-file-upload-AjaxInput'), 'cover', document.getElementById('cv'), 'Cover uploaded successfully!');
/* Stands in for the person ticking KDP's confirmation box in the real browser. */
setInterval(async () => { const st = await (await fetch('/test/state')).json();
  if (st.user_attests && !document.getElementById('answers-ok').value) toggleAttest(); }, 700);
</script>"""


@app.post("/mock-upload")
async def mock_upload(file: UploadFile = File(...), kind: str = Form(...)):
    data = await file.read()
    if kind == "manuscript":
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            ok = z.read("mimetype") == b"application/epub+zip"
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            return {"ok": False, "error": "We could not convert your file: not a valid EPUB."}
    else:
        if not data.startswith(b"\xff\xd8"):
            return {"ok": False, "error": "Cover must be a JPEG or TIFF."}
    STATE["uploads"].append({"kind": kind, "name": file.filename, "bytes": len(data)})
    return {"ok": True, "name": file.filename}


@app.get(BASE + "/title-setup/kindle/{doc}/content")
def content(doc: str, request: Request):
    if not authed(request):
        return RedirectResponse("/ap/signin", 302)
    return page("Kindle eBook Content", CONTENT)


@app.post(BASE + "/title-setup/kindle/{doc}/content")
async def content_post(doc: str, request: Request):
    form = await request.form()
    errs = []
    if form.get("ai_answer") == "n" and any(form.get(k) for k in ("ai_text", "ai_img", "ai_tr")):
        errs.append("AI follow-ups answered although No was chosen.")
    if form.get("q_rights_mgmt") not in ("y", "n"):
        errs.append("Enter a selection for Digital Rights Management.")
    if form.get("ai_answer") not in ("y", "n"):
        errs.append("Specify if you used AI tools.")
    if form.get("ai_answer") == "y":
        for k, t in (("text", "texts"), ("img", "images"), ("tr", "translations")):
            if not form.get(f"ai_{k}"):
                errs.append(f"Select how much of the {t} was AI-generated.")
            elif form.get(f"ai_{k}") != "None" and not form.get(f"ai_{k}_tool"):
                errs.append(f"Name the tool used for the {t}.")
    if not form.get("answers_ok"):
        errs.append("Confirm your answers are accurate and check the box.")
    if errs:
        items = "".join(f"<li>{e}</li>" for e in errs)
        return page("Kindle eBook Content", f'<div class="a-alert-error">Please fix the highlighted error(s) to '
                                             f"continue.<ul>{items}</ul></div>{CONTENT}")
    STATE["content_answers"] = {"drm": form.get("q_rights_mgmt"), "ai": form.get("ai_answer"),
                                **{k: form.get(k) for k in ("ai_text", "ai_img", "ai_tr", "ai_text_tool")}}
    return RedirectResponse(f"{BASE}/title-setup/kindle/{doc}/pricing", 303)


@app.post("/test/user-attests")
def user_attests():
    STATE["user_attests"] = True
    return {"ok": True}


PRICING = """
<form method="post">
<label><input type="checkbox" id="data-is-select" name="select"> Enroll my book in KDP Select</label>
<fieldset><legend>Territories</legend><p>Select the territories for which you hold distribution rights.</p>
<label><input type="radio" name="terrQ" value="all"> All territories (worldwide rights)</label>
<label><input type="radio" name="terrQ" value="some"> Individual territories</label></fieldset>
<input type="radio" name="data[digital][royalty_rate]" value="35_PERCENT">
<input type="radio" name="data[digital][royalty_rate]" value="70_PERCENT">
<div id="data-digital-us-price-input"><input name="price"></div>
<button id="save-announce" type="button">Save as Draft</button>
<button id="save-and-publish-announce" type="submit">Publish Your Kindle eBook</button>
</form>"""


@app.get(BASE + "/title-setup/kindle/{doc}/pricing")
def pricing(doc: str, request: Request):
    if not authed(request):
        return RedirectResponse("/ap/signin", 302)
    return page("Kindle eBook Pricing", PRICING)


@app.post(BASE + "/title-setup/kindle/{doc}/pricing")
async def publish(doc: str, request: Request):
    form = await request.form()
    if form.get("terrQ") != "all":
        return page("Kindle eBook Pricing", '<div class="a-alert-error">Select the territories for which you hold '
                                             'rights.</div>')
    STATE["published"].append({"doc": doc, "price": form.get("price"),
                               "royalty": form.get("data[digital][royalty_rate]")})
    STATE["books"][doc]["status"] = "In review"
    return page("Published", "<h2>Congratulations!</h2><p>Your eBook is being reviewed and will be live in "
                             "up to 72 hours.</p>")


@app.get("/test/make-live/{doc}")
def make_live(doc: str):
    STATE["books"][doc]["status"] = "Live"
    STATE["books"][doc]["asin"] = "B0TESTASIN"
    return {"ok": True}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
