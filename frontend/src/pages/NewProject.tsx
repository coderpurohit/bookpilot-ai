import * as React from "react";
import { useNavigate } from "react-router-dom";
import { BookOpenText, FileText, Lightbulb, PenLine, ShieldCheck, Sparkles, Upload, X } from "lucide-react";
import { api, uploadWithProgress, type ProjectSummary } from "@/lib/api";
import { formatBytes } from "@/lib/utils";
import { IS_LOCAL, useBackend } from "@/lib/backend";
import { PageHeader, errorText, useToast } from "@/components/common";
import { PdfPreview } from "@/components/PdfPreview";
import { Button } from "@/components/ui/button";
import { Card, CardContent, Checkbox, Field, Input, Progress, Textarea } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

const MAX_MB = 650;

const LENGTHS = [
  { key: "short", label: "Short read", hint: "≈12,000 words · ~50 pages · 8 chapters" },
  { key: "standard", label: "Standard", hint: "≈24,000 words · ~95 pages · 10 chapters" },
  { key: "long", label: "Full short book", hint: "≈40,000 words · ~160 pages · 12 chapters (Man's Search for Meaning territory)" },
];
const TOPIC_EXAMPLES = ["Courage", "Starting over", "Finding calm in a busy life", "What my grandmother taught me about patience", "Why small habits change a life"];
const TONES = [
  { key: "reflective", label: "Reflective" },
  { key: "practical", label: "Practical" },
  { key: "narrative", label: "Narrative" },
  { key: "explanatory", label: "Explanatory" },
];

export default function NewProject() {
  const [file, setFile] = React.useState<File | null>(null);
  const [drag, setDrag] = React.useState(false);
  const [rights, setRights] = React.useState(false);
  const [progress, setProgress] = React.useState<number | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [dupId, setDupId] = React.useState<string | null>(null);
  const [pages, setPages] = React.useState<number | null>(null);
  const [mode, setMode] = React.useState<"publish" | "write" | "topic">("publish");
  const [topic, setTopic] = React.useState("");
  const writes = mode !== "publish";
  const [length, setLength] = React.useState("standard");
  const [tone, setTone] = React.useState("reflective");
  const [audience, setAudience] = React.useState("");
  // Remember the author name between books.
  const [author, setAuthorState] = React.useState(() => localStorage.getItem("bookpilot.author") ?? "");
  const setAuthor = (v: string) => {
    setAuthorState(v);
    localStorage.setItem("bookpilot.author", v);
  };
  const [instructions, setInstructions] = React.useState("");
  const input = React.useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const toast = useToast();
  const offline = useBackend() === "offline";

  const choose = async (f: File | undefined) => {
    setError(null);
    setDupId(null);
    setPages(null);
    if (!f || offline) return;
    if (!f.name.toLowerCase().endsWith(".pdf") && f.type !== "application/pdf") return setError("Only PDF files are accepted.");
    if (f.size > MAX_MB * 1024 * 1024) return setError(`The file is ${formatBytes(f.size)}; the limit is ${MAX_MB} MB.`);
    const head = new Uint8Array(await f.slice(0, 1024).arrayBuffer());
    if (!new TextDecoder("latin1").decode(head).includes("%PDF-")) return setError("This file does not look like a PDF (no %PDF header).");
    setFile(f);
    try {
      const pdfjs = await import("pdfjs-dist");
      const d = await pdfjs.getDocument({ data: new Uint8Array(await f.arrayBuffer()) }).promise;
      setPages(d.numPages);
      d.destroy();
    } catch (e) {
      setError(`The PDF could not be read: ${(e as Error).message}`);
    }
  };

  const startTopic = async () => {
    setError(null);
    setProgress(100);
    try {
      const res = await api.post<{ project: ProjectSummary }>("/api/projects/from-topic", { topic, length, tone, audience, author, instructions });
      toast("success", "Book brief created — drafting a plan for your topic.");
      navigate(`/projects/${res.project.id}/writer`);
    } catch (e) {
      setError(errorText(e));
      setProgress(null);
    }
  };

  const upload = async (allowDuplicate = false) => {
    if (mode === "topic") return startTopic();
    if (!file) return;
    setError(null);
    setProgress(0);
    const form = new FormData();
    form.append("file", file);
    form.append("mode", mode);
    if (mode === "write") {
      form.append("length", length);
      form.append("tone", tone);
      form.append("audience", audience);
      form.append("author", author);
      form.append("instructions", instructions);
    }
    try {
      const res = await uploadWithProgress<{ project: ProjectSummary }>(`/api/projects?allow_duplicate=${allowDuplicate}`, form, setProgress);
      toast("success", mode === "write" ? "Uploaded — reading your source material, then drafting a book plan." : "Uploaded — extraction started and the 120-minute timer is running.");
      navigate(`/projects/${res.project.id}/${mode === "write" ? "writer" : "analysis"}`);
    } catch (e) {
      const err = e as { status?: number; detail?: { project_id?: string } };
      if (err.status === 409 && err.detail?.project_id) setDupId(err.detail.project_id);
      setError(errorText(e));
      setProgress(null);
    }
  };

  return (
    <main className="container py-10">
      <PageHeader eyebrow="New book" title={mode === "topic" ? "Write a book from a topic" : mode === "write" ? "Write a book from your PDF" : "Upload your manuscript"} description={mode === "topic" ? "Type a word, a phrase or a sentence. BookPilot turns it into a one-page book brief (PDF) and a local AI writes the book; you approve the plan first." : "PDF files up to 650 MB. Text-based and scanned PDFs are both supported — scanned pages are OCR'd automatically."} />
      <div className="grid gap-6 lg:grid-cols-[1fr_380px]">
        <div className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-3">
            {([
              { key: "publish", icon: BookOpenText, title: "Publish my manuscript", text: "The PDF is your finished book. BookPilot turns it into a Kindle ebook and publishes it." },
              { key: "write", icon: PenLine, title: "Write a book from my PDF", text: "The PDF is source material — notes, research, an article, a draft. A local AI writes a short book from it; you approve the plan." },
              { key: "topic", icon: Lightbulb, title: "Write a book from a topic", text: "No PDF? Type a word, phrase or sentence. A local AI plans and writes a short book on it; you approve the plan." },
            ] as const).map((m) => (
              <button key={m.key} type="button" onClick={() => setMode(m.key)} className={cn("glass rounded-2xl border p-4 text-left transition-colors", mode === m.key ? "border-emerald-400/60 bg-emerald-400/5" : "border-white/10 hover:border-white/20")}>
                <div className="flex items-center gap-2 font-medium"><m.icon className={cn("size-4", mode === m.key ? "text-emerald-300" : "text-muted-foreground")} /> {m.title}</div>
                <div className="mt-1 text-xs text-muted-foreground">{m.text}</div>
              </button>
            ))}
          </div>
          {mode === "topic" ? (
            <Card>
              <CardContent className="space-y-3 pt-5">
                <Field label="Your topic — a word, a phrase or a sentence">
                  <Textarea rows={2} autoFocus value={topic} maxLength={500} onChange={(e) => setTopic(e.target.value)} placeholder="e.g. Courage" className="font-serif text-lg" />
                </Field>
                <div className="flex flex-wrap gap-2">
                  {TOPIC_EXAMPLES.map((t) => (
                    <button key={t} type="button" onClick={() => setTopic(t)} className="rounded-full border border-white/10 px-3 py-1 text-xs text-muted-foreground hover:border-white/20 hover:text-foreground">{t}</button>
                  ))}
                </div>
              </CardContent>
            </Card>
          ) : (
          <div
            onDragOver={(e) => (e.preventDefault(), setDrag(true))}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              choose(e.dataTransfer.files[0]);
            }}
            onClick={() => input.current?.click()}
            className={`glass flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-16 text-center transition-all ${offline ? "pointer-events-none opacity-50" : ""} ${drag ? "border-emerald-400/70 bg-emerald-400/5" : "border-white/10 hover:border-white/20"}`}
          >
            <input ref={input} type="file" accept="application/pdf,.pdf" className="hidden" disabled={offline} onChange={(e) => choose(e.target.files?.[0])} />
            <div className="mb-4 flex size-14 items-center justify-center rounded-2xl bg-emerald-400/10 text-emerald-300"><Upload className="size-6" /></div>
            <div className="font-serif text-xl font-semibold">Drop your PDF here</div>
            <div className="mt-1 text-sm text-muted-foreground">or click to browse</div>
          </div>
          )}

          {file && mode !== "topic" && (
            <Card>
              <CardContent className="flex items-center gap-4 pt-5">
                <FileText className="size-8 text-emerald-300" />
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{file.name}</div>
                  <div className="text-xs text-muted-foreground">{formatBytes(file.size)} · {pages != null ? `${pages} pages` : "reading…"}</div>
                </div>
                <Button size="icon" variant="ghost" onClick={() => (setFile(null), setPages(null))} disabled={progress != null}><X /></Button>
              </CardContent>
            </Card>
          )}

          {writes && (
            <Card>
              <CardContent className="space-y-4 pt-5">
                <Field label="Book length">
                  <div className="grid gap-2 sm:grid-cols-3">
                    {LENGTHS.map((l) => (
                      <button key={l.key} type="button" onClick={() => setLength(l.key)} className={cn("rounded-xl border p-3 text-left text-sm", length === l.key ? "border-emerald-400/60 bg-emerald-400/5" : "border-white/10 hover:border-white/20")}>
                        <div className="font-medium">{l.label}</div>
                        <div className="mt-0.5 text-xs text-muted-foreground">{l.hint}</div>
                      </button>
                    ))}
                  </div>
                </Field>
                <Field label="Tone">
                  <div className="flex flex-wrap gap-2">
                    {TONES.map((t) => (
                      <button key={t.key} type="button" onClick={() => setTone(t.key)} className={cn("rounded-full border px-3 py-1 text-sm", tone === t.key ? "border-emerald-400/60 bg-emerald-400/10 text-emerald-200" : "border-white/10 text-muted-foreground hover:text-foreground")}>{t.label}</button>
                    ))}
                  </div>
                </Field>
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field label="Who is it for?"><Input value={audience} onChange={(e) => setAudience(e.target.value)} placeholder="e.g. first-time managers" /></Field>
                  <Field label="Author name (shown on the book)"><Input value={author} onChange={(e) => setAuthor(e.target.value)} placeholder="Your name or pen name" /></Field>
                </div>
                <Field label="Anything the book must do? (optional)" hint="The model follows this in every chapter.">
                  <Textarea rows={2} value={instructions} onChange={(e) => setInstructions(e.target.value)} placeholder="e.g. Keep it hopeful; end each chapter with one practical question." />
                </Field>
                <p className="text-xs text-muted-foreground">Writing runs on {IS_LOCAL ? "this computer with your" : "the BookPilot PC with its"} local Ollama model — no paid API. {mode === "topic" ? "With no source material, the model writes from reflection and general knowledge and is told never to state statistics, studies, quotations or named experts — still check every claim before publishing. Best for ideas, reflection and self-help; for factual subjects, use a PDF of real material." : "The book is grounded in your PDF: facts, names and figures come only from it."} Amazon requires you to declare AI-generated text; BookPilot sets that answer to “Yes”.</p>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardContent className="space-y-4 pt-5">
              <Checkbox
                checked={rights}
                onChange={setRights}
                label={mode === "topic" ? "I will review the book and take responsibility for publishing it under my name." : mode === "write" ? "I own this source material or have the right to build a book from it." : "I own this manuscript or hold the rights to publish it."}
                description="Do not upload someone else's copyrighted work. You'll confirm rights again before anything is sent to Amazon."
              />
              {error && (
                <div className="rounded-lg border border-red-400/30 bg-red-500/10 p-3 text-sm text-red-200">
                  {error}
                  {dupId && (
                    <div className="mt-2 flex gap-2">
                      <Button size="sm" variant="secondary" onClick={() => navigate(`/projects/${dupId}/analysis`)}>Open existing project</Button>
                      <Button size="sm" variant="outline" onClick={() => upload(true)}>Upload as a new project anyway</Button>
                    </div>
                  )}
                </div>
              )}
              {progress != null && (
                <div>
                  <div className="mb-1.5 flex justify-between text-xs text-muted-foreground"><span>{mode === "topic" ? "Creating the book brief…" : progress < 100 ? "Uploading" : "Validating PDF…"}</span><span>{progress}%</span></div>
                  <Progress value={progress} />
                </div>
              )}
              <Button size="lg" className="w-full" disabled={offline || !rights || (mode === "topic" ? topic.trim().length < 2 : !file || pages == null)} loading={progress != null} onClick={() => upload(false)}>
                {mode === "topic" ? <><Sparkles /> Plan my book</> : <><Upload /> {mode === "write" ? "Upload and plan my book" : "Upload and start the 120-minute workflow"}</>}
              </Button>
              {offline && <p className="text-center text-xs text-amber-200">Not available here: this page isn't connected to a running BookPilot app. See the notice at the top.</p>}
            </CardContent>
          </Card>
          <div className="flex items-start gap-2 text-xs text-muted-foreground">
            <ShieldCheck className="mt-0.5 size-4 shrink-0 text-emerald-300" /> {IS_LOCAL ? "Files stay on this computer." : "Files go only to the PC that runs BookPilot. Everyone with the password can see the books there."} The original PDF is stored read-only and never modified.
          </div>
        </div>
        <div>{mode === "topic" ? (
          <Card>
            <CardContent className="space-y-3 pt-5 text-sm text-muted-foreground">
              <div className="flex items-center gap-2 font-medium text-foreground"><Lightbulb className="size-4 text-emerald-300" /> Topics that work well</div>
              <p>Ideas a thoughtful person can write about from experience: courage, grief, discipline, starting over, friendship, work and meaning.</p>
              <p>A single word is fine — the AI picks a meaningful angle, and you can edit the title and every chapter in the plan before it writes.</p>
              <p>Avoid topics that need exact facts (medicine, law, history, finance). A small local model can invent details; for those, use “Write a book from my PDF” with real source material.</p>
            </CardContent>
          </Card>
        ) : file && pages != null ? <PdfPreview source={file} /> : <div className="flex aspect-[1/1.3] items-center justify-center rounded-xl border border-dashed border-white/10 text-sm text-muted-foreground">PDF preview</div>}</div>
      </div>
    </main>
  );
}
