import * as React from "react";
import { Bold, Check, CheckCircle2, Eye, EyeOff, GitCompare, Heading2, History, Italic, ListTree, Merge, Pilcrow, RotateCcw, Save, Scissors, Sparkles, Trash2, Wand2 } from "lucide-react";
import { api, F, P, type Chapter, type ChapterSummary, type Suggestion } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { cn, relativeTime } from "@/lib/utils";
import { EmptyState, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardHeader, CardTitle, Checkbox, Dialog, Input, Select } from "@/components/ui/primitives";

type Panel = "suggestions" | "diff" | "history" | "toc" | null;

/** Chapter HTML stores images as images/<file>; the editor shows them from the API. */
/** "Detected by …" text for any detection value, including unknown methods and plain strings. */
function detectionLabel(d: Chapter["detection"]): string {
  if (!d) return "";
  if (typeof d === "string") return d.charAt(0).toUpperCase() + d.slice(1);
  const method = String(d.method ?? "");
  if (method === "local_ai") return "Written by local AI";
  const how = method ? method.replace(/_/g, " ") : "unknown method";
  return d.reason ? `Detected by ${how}: ${d.reason}` : `Detected by ${how}`;
}

const toEditor = (html: string | null | undefined, pid: string) => (html ?? "").replace(/(<img[^>]*?src=")images\//g, `$1${F(pid)}/images/`);
// Any session: the editor may have been filled before the last sign-in.
const fromEditor = (html: string, pid: string) => html.replace(new RegExp(`[^"'\\s]*/api/projects/${pid}/images/`, "g"), "images/");

export default function Studio() {
  const { pid, project, refresh, version } = useProject();
  const list = useResource<ChapterSummary[]>(`${P(pid)}/chapters`);
  const [sel, setSel] = React.useState<string | null>(null);
  const [panel, setPanel] = React.useState<Panel>(null);
  const [approveOpen, setApproveOpen] = React.useState<{ pages: number[]; message: string } | null>(null);
  const toast = useToast();
  React.useEffect(() => void list.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  const chapters = list.data ?? [];
  React.useEffect(() => {
    if (!sel && chapters.length) setSel((chapters.find((c) => c.kind === "chapter" && c.include) ?? chapters[0]).id);
    if (sel && chapters.length && !chapters.some((c) => c.id === sel)) setSel(chapters[0].id);
  }, [chapters, sel]);

  const included = chapters.filter((c) => c.include);
  const words = included.reduce((n, c) => n + c.word_count, 0);

  const approve = async (ack = false) => {
    try {
      await api.post(`${P(pid)}/manuscript/approve`, { acknowledge_missing: ack });
      toast("success", "Manuscript approved.");
      setApproveOpen(null);
      refresh();
    } catch (e) {
      const err = e as { status?: number; detail?: { message: string; pages: number[] } };
      if (err.status === 409 && err.detail?.pages) setApproveOpen({ pages: err.detail.pages, message: err.detail.message });
      else toast("error", errorText(e));
    }
  };

  const redetect = async () => {
    if (!confirm("Re-detect chapters from the PDF? This replaces the current chapters and your edits. A backup of the current version of every chapter is kept in its revision history.")) return;
    try {
      await api.post(`${P(pid)}/structure?force=true`);
      toast("info", "Re-detecting chapters…");
      setSel(null);
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  if (!list.loading && !chapters.length) {
    return (
      <EmptyState icon={<ListTree />} title="No chapters yet" action={<Button onClick={() => api.post(`${P(pid)}/structure`).then(refresh).catch((e) => toast("error", errorText(e)))}>Detect chapters</Button>}>
        Chapters appear here once extraction and structuring finish.
      </EmptyState>
    );
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[280px_1fr]">
      <aside className="space-y-4">
        <Card>
          <CardContent className="space-y-3 pt-5">
            {project?.manuscript_approved_at ? (
              <div className="flex items-center gap-2 text-sm text-emerald-300"><CheckCircle2 className="size-4" /> Approved {relativeTime(project.manuscript_approved_at)}</div>
            ) : (
              <div className="text-sm text-muted-foreground">Review every chapter, then approve the manuscript.</div>
            )}
            <div className="text-xs text-muted-foreground">{included.length} chapters in the book · {words.toLocaleString()} words</div>
            <Button className="w-full" disabled={!!project?.manuscript_approved_at} onClick={() => approve(false)}>
              <Check /> {project?.manuscript_approved_at ? "Approved" : "Approve manuscript"}
            </Button>
          </CardContent>
        </Card>
        <div className="glass max-h-[70vh] overflow-y-auto rounded-2xl p-2">
          {chapters.map((c) => (
            <button
              key={c.id}
              onClick={() => setSel(c.id)}
              className={cn("group flex w-full items-start gap-2 rounded-lg px-3 py-2 text-left text-sm transition-colors", sel === c.id ? "bg-white/[0.07]" : "hover:bg-white/[0.03]", !c.include && "opacity-50")}
            >
              <span className={cn("mt-0.5 w-5 shrink-0 font-mono text-[11px] text-muted-foreground", c.level === 2 && "pl-2")}>{c.position + 1}</span>
              <span className="min-w-0 flex-1">
                <span className={cn("block truncate", c.kind !== "chapter" && "italic")}>{c.title}</span>
                <span className="text-[11px] text-muted-foreground">
                  {c.kind !== "chapter" && `${c.kind} matter · `}{c.word_count.toLocaleString()} words{c.edited && " · edited"}{!c.include && " · excluded"}
                </span>
              </span>
            </button>
          ))}
        </div>
        <Button variant="ghost" size="sm" className="w-full" onClick={redetect}><Wand2 /> Re-detect chapters from PDF</Button>
      </aside>

      <div className="min-w-0">
        {sel && (
          <ChapterEditor
            key={sel}
            pid={pid}
            cid={sel}
            panel={panel}
            setPanel={setPanel}
            isLast={chapters[chapters.length - 1]?.id === sel}
            onListChanged={(newSel) => {
              list.refresh();
              refresh();
              if (newSel) setSel(newSel);
            }}
          />
        )}
      </div>

      <Dialog
        open={!!approveOpen}
        onClose={() => setApproveOpen(null)}
        title="Some PDF pages could not be read"
        footer={
          <>
            <Button variant="ghost" onClick={() => setApproveOpen(null)}>Go back and fix</Button>
            <Button onClick={() => approve(true)}>I restored or intentionally omitted them</Button>
          </>
        }
      >
        <p className="text-sm text-muted-foreground">{approveOpen?.message}</p>
        <p className="mt-3 text-sm">Pages: <span className="font-mono">{approveOpen?.pages.join(", ")}</span></p>
      </Dialog>
    </div>
  );
}

function ChapterEditor({ pid, cid, panel, setPanel, isLast, onListChanged }: { pid: string; cid: string; panel: Panel; setPanel: (p: Panel) => void; isLast: boolean; onListChanged: (sel?: string) => void }) {
  const ch = useResource<Chapter>(`${P(pid)}/chapters/${cid}`);
  const editor = React.useRef<HTMLDivElement>(null);
  const [dirty, setDirty] = React.useState(false);
  const [title, setTitle] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const [showOriginal, setShowOriginal] = React.useState(false);
  const toast = useToast();
  const c = ch.data;

  React.useEffect(() => {
    if (c && editor.current && !dirty) {
      editor.current.innerHTML = toEditor(c.content, pid);
      setTitle(c.title);
    }
  }, [c, pid]); // eslint-disable-line react-hooks/exhaustive-deps

  // Warn before leaving with unsaved edits.
  React.useEffect(() => {
    if (!dirty) return;
    const h = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [dirty]);

  const put = async (body: Record<string, unknown>, msg?: string) => {
    setSaving(true);
    try {
      const d = await api.put<Chapter>(`${P(pid)}/chapters/${cid}`, body);
      setDirty(false);
      ch.setData(d);
      if (editor.current) editor.current.innerHTML = toEditor(d.content, pid);
      if (msg) toast("success", msg);
      onListChanged();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setSaving(false);
    }
  };

  const save = () => put({ content: fromEditor(editor.current?.innerHTML ?? "", pid), title, note: "manual edit" }, "Chapter saved (previous version kept in history)");

  const blockIndexAtCaret = (): number | null => {
    const s = window.getSelection();
    if (!s?.anchorNode || !editor.current?.contains(s.anchorNode)) return null;
    let n: Node | null = s.anchorNode;
    while (n && n.parentNode !== editor.current) n = n.parentNode;
    if (!n) return null;
    return Array.from(editor.current.children).indexOf(n as Element);
  };

  const split = async () => {
    if (dirty) return toast("error", "Save your edits before splitting.");
    const idx = blockIndexAtCaret();
    if (idx == null || idx <= 0) return toast("info", "Click inside the paragraph or heading where the new chapter should begin, then press Split.");
    try {
      const r = await api.post<{ new_id: string }>(`${P(pid)}/chapters/${cid}/split`, { block_index: idx });
      toast("success", "Chapter split");
      onListChanged(r.new_id);
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const merge = async () => {
    if (dirty) return toast("error", "Save your edits before merging.");
    if (!confirm("Merge the next chapter into this one? Its title becomes a section heading.")) return;
    try {
      await api.post(`${P(pid)}/chapters/${cid}/merge-next`);
      toast("success", "Chapters merged");
      ch.refresh();
      onListChanged();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const del = async () => {
    if (!confirm(`Delete “${c?.title}” permanently? Excluding it from the book is usually better.`)) return;
    try {
      await api.del(`${P(pid)}/chapters/${cid}?confirm=true`);
      toast("success", "Chapter deleted");
      onListChanged();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const restoreOriginal = async () => {
    if (!confirm("Replace this chapter with the originally extracted text? Your current version is kept in history.")) return;
    try {
      const d = await api.post<Chapter>(`${P(pid)}/chapters/${cid}/restore-original`);
      ch.setData(d);
      setDirty(false);
      if (editor.current) editor.current.innerHTML = toEditor(d.content, pid);
      onListChanged();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const fmt = (cmd: string, arg?: string) => {
    editor.current?.focus();
    document.execCommand(cmd, false, arg);
    setDirty(true);
  };

  if (!c) return <div className="h-96 animate-pulse rounded-2xl bg-white/[0.02]" />;

  return (
    <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
      <Card className="min-w-0">
        <div className="sticky top-16 z-10 flex flex-wrap items-center gap-1 rounded-t-2xl border-b hairline bg-navy-900/95 p-2 backdrop-blur">
          <Button size="icon" variant="ghost" title="Bold" onClick={() => fmt("bold")}><Bold /></Button>
          <Button size="icon" variant="ghost" title="Italic" onClick={() => fmt("italic")}><Italic /></Button>
          <Button size="icon" variant="ghost" title="Section heading" onClick={() => fmt("formatBlock", "h2")}><Heading2 /></Button>
          <Button size="icon" variant="ghost" title="Paragraph" onClick={() => fmt("formatBlock", "p")}><Pilcrow /></Button>
          <span className="mx-1 h-5 w-px bg-white/10" />
          <Button size="sm" variant="ghost" title="Start a new chapter at the caret" onClick={split}><Scissors /> Split</Button>
          {!isLast && <Button size="sm" variant="ghost" onClick={merge}><Merge /> Merge next</Button>}
          <Button size="sm" variant="ghost" onClick={() => setShowOriginal((v) => !v)}>{showOriginal ? <EyeOff /> : <Eye />} Original</Button>
          <div className="ml-auto flex items-center gap-2">
            {dirty && <span className="text-xs text-amber-300">Unsaved</span>}
            <Button size="sm" onClick={save} loading={saving} disabled={!dirty && title === c.title}><Save /> Save</Button>
          </div>
        </div>
        <CardContent className="pt-6">
          <Input value={title} onChange={(e) => (setTitle(e.target.value), setDirty(true))} aria-label="Chapter title" className="mb-3 h-12 w-full border-transparent bg-transparent px-0 font-serif text-2xl font-semibold focus-visible:ring-0" />
          <div className="mb-4 flex flex-wrap items-center gap-3">
            <Select value={c.kind} onChange={(e) => put({ kind: e.target.value })} className="w-36">
              <option value="front">Front matter</option>
              <option value="chapter">Chapter</option>
              <option value="part">Part divider</option>
              <option value="back">Back matter</option>
            </Select>
            <Select value={String(c.level)} onChange={(e) => put({ level: Number(e.target.value) })} className="w-28" title="TOC level">
              <option value="1">Level 1</option>
              <option value="2">Level 2</option>
            </Select>
          </div>
          <div className="mb-4 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            <Checkbox checked={c.include} onChange={(v) => put({ include: v }, v ? "Included in the book" : "Excluded from the book")} label={<span className="text-xs">Include in ebook</span>} />
            {c.source_pages?.length ? <span>PDF pages {c.source_pages[0]}–{c.source_pages[c.source_pages.length - 1]}</span> : null}
            {detectionLabel(c.detection) && <span title={typeof c.detection === "object" ? c.detection?.note : undefined}>{detectionLabel(c.detection)}</span>}
          </div>
          {showOriginal ? (
            <div className="grid gap-4 md:grid-cols-2">
              <div>
                <div className="mb-2 text-xs uppercase tracking-wider text-muted-foreground">Extracted original</div>
                <div className="manuscript max-h-[70vh] overflow-y-auto rounded-xl bg-navy-950/40 p-5 opacity-80" dangerouslySetInnerHTML={{ __html: toEditor(c.original_content, pid) }} />
              </div>
              <div>
                <div className="mb-2 text-xs uppercase tracking-wider text-muted-foreground">Your version</div>
                <div ref={editor} contentEditable suppressContentEditableWarning onInput={() => setDirty(true)} className="manuscript max-h-[70vh] overflow-y-auto rounded-xl bg-navy-950/40 p-5 outline-none" />
              </div>
            </div>
          ) : (
            <div ref={editor} contentEditable suppressContentEditableWarning onInput={() => setDirty(true)} className="manuscript min-h-[50vh] rounded-xl p-1 outline-none focus:ring-1 focus:ring-emerald-400/20" />
          )}
        </CardContent>
      </Card>

      <div className="space-y-3">
        <div className="grid grid-cols-4 gap-1 rounded-xl border hairline bg-navy-950/50 p-1">
          {([
            ["suggestions", Sparkles, "Suggest"],
            ["diff", GitCompare, "Changes"],
            ["history", History, "History"],
            ["toc", ListTree, "TOC"],
          ] as const).map(([k, Icon, label]) => (
            <button key={k} onClick={() => setPanel(panel === k ? null : k)} className={cn("flex flex-col items-center gap-1 rounded-lg py-2 text-[11px]", panel === k ? "bg-white/[0.07] text-foreground" : "text-muted-foreground hover:text-foreground")}>
              <Icon className="size-4" /> {label}
            </button>
          ))}
        </div>
        {panel === "suggestions" && <SuggestionsPanel pid={pid} cid={cid} dirty={dirty} onApplied={(d) => (ch.setData(d), editor.current && (editor.current.innerHTML = toEditor(d.content, pid)), onListChanged())} />}
        {panel === "diff" && <DiffPanel pid={pid} cid={cid} version={c.updated_at} onRestoreOriginal={restoreOriginal} />}
        {panel === "history" && <HistoryPanel pid={pid} cid={cid} version={c.updated_at} onRestored={(d) => (ch.setData(d), setDirty(false), editor.current && (editor.current.innerHTML = toEditor(d.content, pid)), onListChanged())} />}
        {panel === "toc" && <TocPanel pid={pid} version={c.updated_at} />}
        {!panel && (
          <Card>
            <CardContent className="space-y-2 pt-5 text-sm text-muted-foreground">
              <p>Edit text directly. Saving keeps the previous version in History, and resets manuscript approval.</p>
              <p>Use <b className="text-foreground">Split</b> to start a new chapter at the caret, and <b className="text-foreground">Suggest</b> for typo and formatting fixes — never applied without your click.</p>
              <Button size="sm" variant="ghost" className="text-red-300" onClick={del}><Trash2 /> Delete chapter</Button>
            </CardContent>
          </Card>
        )}
      </div>
    </div>
  );
}

function SuggestionsPanel({ pid, cid, dirty, onApplied }: { pid: string; cid: string; dirty: boolean; onApplied: (c: Chapter) => void }) {
  const [data, setData] = React.useState<{ suggestions: Suggestion[]; ai: { used: boolean; error?: string; model?: string }; note: string } | null>(null);
  const [loading, setLoading] = React.useState(false);
  const toast = useToast();
  const load = async () => {
    setLoading(true);
    try {
      setData(await api.post(`${P(pid)}/chapters/${cid}/suggestions`));
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setLoading(false);
    }
  };
  const apply = async (s: Suggestion, i: number) => {
    if (dirty) return toast("error", "Save your edits first.");
    try {
      const d = await api.post<Chapter>(`${P(pid)}/chapters/${cid}/apply-suggestion`, { original: s.original, replacement: s.replacement });
      onApplied(d);
      setData((x) => x && { ...x, suggestions: x.suggestions.filter((_, j) => j !== i) });
    } catch (e) {
      toast("error", errorText(e));
    }
  };
  return (
    <Card>
      <CardHeader className="pb-3"><CardTitle className="text-base">Suggestions</CardTitle></CardHeader>
      <CardContent className="space-y-3">
        <Button size="sm" variant="secondary" className="w-full" loading={loading} onClick={load}><Sparkles /> {data ? "Check again" : "Check this chapter"}</Button>
        {data && (
          <p className="text-xs text-muted-foreground">
            {data.ai.used ? `Rules + local AI (${data.ai.model}).` : `Rule-based checks${data.ai.error ? ` — local AI unavailable: ${data.ai.error}` : ""}.`} {data.note}
          </p>
        )}
        {data?.suggestions.length === 0 && <p className="text-sm text-emerald-300">No issues found.</p>}
        {data?.suggestions.map((s, i) => (
          <div key={i} className="rounded-lg border hairline bg-navy-950/40 p-3 text-sm">
            <div className="mb-1 flex items-center justify-between">
              <span className="text-xs text-muted-foreground">{s.reason}</span>
              <Badge variant="secondary">{s.source}</Badge>
            </div>
            <div className="font-mono text-xs">
              <span className="bg-red-500/15 text-red-200 line-through">{s.original}</span> → <span className="bg-emerald-500/15 text-emerald-200">{s.replacement}</span>
            </div>
            {s.context && <div className="mt-1 truncate text-xs italic text-muted-foreground">…{s.context}…</div>}
            <div className="mt-2 flex justify-end gap-2">
              <Button size="sm" variant="ghost" onClick={() => setData((x) => x && { ...x, suggestions: x.suggestions.filter((_, j) => j !== i) })}>Dismiss</Button>
              <Button size="sm" variant="secondary" onClick={() => apply(s, i)}>Apply</Button>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function DiffPanel({ pid, cid, version, onRestoreOriginal }: { pid: string; cid: string; version: string; onRestoreOriginal: () => void }) {
  const d = useResource<{ ops: { op: string; count?: number; original: string[]; edited: string[] }[]; original_words: number; edited_words: number; changed: boolean }>(`${P(pid)}/chapters/${cid}/diff?v=${encodeURIComponent(version)}`);
  return (
    <Card>
      <CardHeader className="pb-3"><CardTitle className="text-base">Original vs edited</CardTitle></CardHeader>
      <CardContent className="space-y-2 text-sm">
        {d.data && !d.data.changed && <p className="text-muted-foreground">No changes from the extracted text.</p>}
        {d.data?.changed && (
          <>
            <p className="text-xs text-muted-foreground">{d.data.original_words.toLocaleString()} → {d.data.edited_words.toLocaleString()} words</p>
            <div className="max-h-[55vh] space-y-2 overflow-y-auto">
              {d.data.ops.filter((o) => o.op !== "equal").map((o, i) => (
                <div key={i} className="rounded-lg bg-navy-950/40 p-2 text-xs">
                  {o.original.map((t, j) => <p key={`o${j}`} className="mb-1 bg-red-500/10 text-red-200 line-through">{t}</p>)}
                  {o.edited.map((t, j) => <p key={`e${j}`} className="bg-emerald-500/10 text-emerald-200">{t}</p>)}
                </div>
              ))}
            </div>
            <Button size="sm" variant="ghost" onClick={onRestoreOriginal}><RotateCcw /> Restore extracted text</Button>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function HistoryPanel({ pid, cid, version, onRestored }: { pid: string; cid: string; version: string; onRestored: (c: Chapter) => void }) {
  const revs = useResource<{ id: number; title: string; note: string; created_at: string; word_count: number }[]>(`${P(pid)}/chapters/${cid}/revisions?v=${encodeURIComponent(version)}`);
  const toast = useToast();
  const restore = async (rid: number) => {
    try {
      onRestored(await api.post<Chapter>(`${P(pid)}/chapters/${cid}/revisions/${rid}/restore`));
      toast("success", "Restored (the replaced version was saved to history too)");
      revs.refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };
  return (
    <Card>
      <CardHeader className="pb-3"><CardTitle className="text-base">Version history</CardTitle></CardHeader>
      <CardContent className="space-y-2">
        {revs.data?.length === 0 && <p className="text-sm text-muted-foreground">No earlier versions yet.</p>}
        {revs.data?.map((r) => (
          <div key={r.id} className="flex items-center gap-2 rounded-lg bg-navy-950/40 px-3 py-2 text-sm">
            <div className="min-w-0 flex-1">
              <div className="truncate">{r.note}</div>
              <div className="text-xs text-muted-foreground">{relativeTime(r.created_at)} · {r.word_count.toLocaleString()} words</div>
            </div>
            <Button size="sm" variant="ghost" onClick={() => restore(r.id)}>Restore</Button>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function TocPanel({ pid, version }: { pid: string; version: string }) {
  const toc = useResource<{ id: string; title: string; kind: string; sections: string[] }[]>(`${P(pid)}/toc?v=${encodeURIComponent(version)}`);
  return (
    <Card>
      <CardHeader className="pb-3"><CardTitle className="text-base">Table of contents</CardTitle></CardHeader>
      <CardContent>
        <ol className="space-y-1.5 text-sm">
          {toc.data?.map((t) => (
            <li key={t.id}>
              <span className={cn(t.kind !== "chapter" && "italic text-muted-foreground")}>{t.title}</span>
              {t.sections.length > 0 && (
                <ul className="ml-4 mt-1 space-y-0.5 text-xs text-muted-foreground">
                  {t.sections.map((s, i) => <li key={i}>{s}</li>)}
                </ul>
              )}
            </li>
          ))}
        </ol>
        <p className="mt-3 text-xs text-muted-foreground">The ebook's navigation is generated from this. Section headings (H2) appear as sub-entries.</p>
      </CardContent>
    </Card>
  );
}
