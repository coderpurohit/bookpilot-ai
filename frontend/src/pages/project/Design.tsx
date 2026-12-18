import * as React from "react";
import { Check, CheckCircle2, Download, ImagePlus, Loader2, Plus, Sparkles, Wand2, X } from "lucide-react";
import { api, F, P, type CoverAsset, type Metadata, type Task } from "@/lib/api";
import { useResource, withLiveProgress } from "@/lib/hooks";
import { cn, formatBytes } from "@/lib/utils";
import { IssueRow, TaskProgress, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Checkbox, Field, Input, Select, Textarea } from "@/components/ui/primitives";

const LANGUAGES: [string, string][] = [
  ["en", "English"], ["es", "Spanish"], ["fr", "French"], ["de", "German"], ["it", "Italian"], ["pt", "Portuguese"], ["nl", "Dutch"],
  ["ja", "Japanese"], ["hi", "Hindi"], ["ta", "Tamil"], ["mr", "Marathi"], ["ml", "Malayalam"], ["gu", "Gujarati"], ["zh", "Chinese"],
  ["ar", "Arabic"], ["sv", "Swedish"], ["da", "Danish"], ["no", "Norwegian"], ["fi", "Finnish"], ["pl", "Polish"],
];
const ROLES = ["Editor", "Foreword", "Illustrator", "Introduction", "Narrator", "Photographer", "Preface", "Translator"];

export default function Design() {
  return (
    <div className="grid gap-6 xl:grid-cols-[1fr_520px]">
      <MetadataEditor />
      <CoverStudio />
    </div>
  );
}

/* ================================================================== metadata */
function MetadataEditor() {
  const { pid, project, workflow, lastEvent, refresh, version } = useProject();
  const res = useResource<Metadata>(`${P(pid)}/metadata`);
  const [m, setM] = React.useState<Metadata | null>(null);
  const [dirty, setDirty] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [useAi, setUseAi] = React.useState(true);
  const toast = useToast();

  React.useEffect(() => {
    if (res.data && !dirty) setM(res.data);
  }, [res.data]); // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => void res.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  const genTask = withLiveProgress(workflow?.tasks.filter((t) => t.job_type === "generate_metadata").slice(-1)[0] ?? null, lastEvent) as Task | null;
  const set = <K extends keyof Metadata>(k: K, v: Metadata[K]) => {
    setM((x) => x && { ...x, [k]: v });
    setDirty(true);
  };

  const save = async () => {
    if (!m) return null;
    setSaving(true);
    try {
      const { approved, approved_at, suggestions, suggestion_source, issues, ...body } = m; // eslint-disable-line @typescript-eslint/no-unused-vars
      const d = await api.put<Metadata>(`${P(pid)}/metadata`, body);
      setM(d);
      res.setData(d);
      setDirty(false);
      refresh();
      return d;
    } catch (e) {
      toast("error", errorText(e));
      return null;
    } finally {
      setSaving(false);
    }
  };

  const approve = async () => {
    if (dirty && !(await save())) return;
    try {
      const d = await api.post<Metadata>(`${P(pid)}/metadata/approve`);
      setM({ ...d, issues: m?.issues ?? [] });
      toast("success", "Metadata approved");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const generate = async () => {
    if (dirty && !(await save())) return;
    try {
      await api.post(`${P(pid)}/metadata/generate?use_ai=${useAi}`);
      toast("info", "Generating suggestions…");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  if (!m) return <div className="h-96 animate-pulse rounded-2xl bg-white/[0.02]" />;
  const sug = m.suggestions;
  const kw = [...m.keywords, ...Array(Math.max(0, 7 - m.keywords.length)).fill("")].slice(0, 7);
  const cats = [...m.categories, ...Array(Math.max(0, 3 - m.categories.length)).fill("")].slice(0, 3);
  // A written book is still being planned or written: BookPilot fills these in when it finishes.
  const waitingForWriter = project?.mode === "write" && !sug && !m.approved;
  const fieldErr = (f: string) => (waitingForWriter ? undefined : m.issues.find((i) => i.field === f && i.severity === "error")?.message);

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex-row items-start justify-between gap-4">
          <div>
            <CardTitle>Book metadata</CardTitle>
            <CardDescription>Everything here is entered into KDP's details page exactly as written. All suggestions are editable.</CardDescription>
          </div>
          {m.approved ? <Badge><CheckCircle2 className="size-3" /> Approved</Badge> : <Badge variant="warning">Not approved</Badge>}
        </CardHeader>
        <CardContent className="space-y-5">
          {waitingForWriter && (
            <div className="flex items-start gap-3 rounded-xl bg-amber-400/[0.08] p-4 text-sm ring-1 ring-amber-400/25">
              <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-amber-300" />
              <div>
                <div className="font-medium">Your book is still being written. Nothing to type here yet.</div>
                <div className="mt-1 text-muted-foreground">
                  When writing finishes, BookPilot fills in the real title and subtitle, the book description, 7 keywords, categories and a cover by itself. Then you just check them and click Approve. Follow progress on the Writer tab.
                </div>
              </div>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3 rounded-xl bg-emerald-400/[0.04] p-3 ring-1 ring-emerald-400/10">
            <Sparkles className="size-4 text-emerald-300" />
            <span className="flex-1 text-sm">{sug ? `Suggestions ready (${m.suggestion_source === "ai" ? "local AI" : "rule-based"}). Use the ✦ buttons to apply them.` : "Generate suggestions from your manuscript."}</span>
            <Checkbox checked={useAi} onChange={setUseAi} label={<span className="text-xs">Use local AI if available</span>} />
            <Button size="sm" variant="secondary" onClick={generate} disabled={genTask?.status === "running" || genTask?.status === "pending"}><Wand2 /> {sug ? "Regenerate" : "Suggest"}</Button>
          </div>
          {genTask && (genTask.status === "running" || genTask.status === "pending" || genTask.status === "failed") && <TaskProgress task={genTask} pid={pid} onChanged={refresh} />}

          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Title" error={fieldErr("title")} hint={<SugBtn show={!!sug?.title && sug.title !== m.title} onClick={() => set("title", sug!.title)} text={sug?.title} />}>
              <Input value={m.title} onChange={(e) => set("title", e.target.value)} />
            </Field>
            <Field label="Subtitle (optional)" error={fieldErr("subtitle")} hint={<SugBtn show={!!sug?.subtitle && sug.subtitle !== m.subtitle} onClick={() => set("subtitle", sug!.subtitle)} text={sug?.subtitle} />}>
              <Input value={m.subtitle} onChange={(e) => set("subtitle", e.target.value)} />
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
            <Field label="Prefix"><Input value={m.author_prefix} onChange={(e) => set("author_prefix", e.target.value)} placeholder="Dr." /></Field>
            <Field label="First name" error={fieldErr("author")}><Input value={m.author_first} onChange={(e) => set("author_first", e.target.value)} /></Field>
            <Field label="Middle"><Input value={m.author_middle} onChange={(e) => set("author_middle", e.target.value)} /></Field>
            <Field label="Last name"><Input value={m.author_last} onChange={(e) => set("author_last", e.target.value)} /></Field>
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between">
              <span className="text-sm font-medium">Contributors</span>
              <Button size="sm" variant="ghost" onClick={() => set("contributors", [...m.contributors, { role: "Editor", first: "", last: "" }])}><Plus /> Add</Button>
            </div>
            <div className="space-y-2">
              {m.contributors.map((c, i) => (
                <div key={i} className="flex gap-2">
                  <Select value={c.role} onChange={(e) => set("contributors", m.contributors.map((x, j) => (j === i ? { ...x, role: e.target.value } : x)))} className="w-40">
                    {ROLES.map((r) => <option key={r}>{r}</option>)}
                  </Select>
                  <Input placeholder="First name" value={c.first} onChange={(e) => set("contributors", m.contributors.map((x, j) => (j === i ? { ...x, first: e.target.value } : x)))} />
                  <Input placeholder="Last name" value={c.last} onChange={(e) => set("contributors", m.contributors.map((x, j) => (j === i ? { ...x, last: e.target.value } : x)))} />
                  <Button size="icon" variant="ghost" onClick={() => set("contributors", m.contributors.filter((_, j) => j !== i))}><X /></Button>
                </div>
              ))}
            </div>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Series name (optional)"><Input value={m.series_name} onChange={(e) => set("series_name", e.target.value)} /></Field>
            <div className="grid grid-cols-2 gap-4">
              <Field label="Series #"><Input value={m.series_number} onChange={(e) => set("series_number", e.target.value)} /></Field>
              <Field label="Edition #"><Input value={m.edition} onChange={(e) => set("edition", e.target.value)} /></Field>
            </div>
          </div>

          <Field label={`Description (${m.description.length.toLocaleString()} / 4,000 characters)`} error={fieldErr("description")} hint={<SugBtn show={!!sug?.description && sug.description !== m.description} onClick={() => set("description", sug!.description)} text="Use suggested description" />}>
            <Textarea rows={8} value={m.description} onChange={(e) => set("description", e.target.value)} />
          </Field>

          <div>
            <div className="mb-2 flex items-center justify-between">
              <span className="text-sm font-medium">Keywords (up to 7, 50 characters each)</span>
              {sug?.keywords?.length ? <Button size="sm" variant="ghost" onClick={() => set("keywords", sug.keywords.slice(0, 7))}><Sparkles /> Use suggested</Button> : null}
            </div>
            <div className="grid gap-2 md:grid-cols-2">
              {kw.map((k, i) => (
                <Input key={i} value={k} placeholder={`Keyword ${i + 1}`} maxLength={50} onChange={(e) => set("keywords", kw.map((x, j) => (j === i ? e.target.value : x)))} />
              ))}
            </div>
            {fieldErr("keywords") && <p className="mt-1 text-xs text-red-300">{fieldErr("keywords")}</p>}
          </div>

          <div>
            <div className="mb-2 text-sm font-medium">Categories (up to 3)</div>
            <p className="mb-2 text-xs text-muted-foreground">KDP's category picker changes often, so BookPilot fills the browse path you choose here when it matches, and otherwise asks you to pick the closest one in the KDP window.</p>
            <div className="space-y-2">
              {cats.map((c, i) => (
                <Input key={i} value={c} placeholder="e.g. Nonfiction › Self-Help › Personal Transformation" onChange={(e) => set("categories", cats.map((x, j) => (j === i ? e.target.value : x)))} />
              ))}
            </div>
            {sug?.categories?.length ? (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {sug.categories.map((c) => (
                  <button key={c.category} title={c.reason} disabled={m.categories.includes(c.category) || m.categories.filter(Boolean).length >= 3} onClick={() => set("categories", [...m.categories.filter(Boolean), c.category])} className="rounded-full border hairline px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground disabled:opacity-40">
                    + {c.category}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Language">
              <Select value={m.language} onChange={(e) => set("language", e.target.value)}>
                {LANGUAGES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                {!LANGUAGES.some(([k]) => k === m.language) && <option value={m.language}>{m.language}</option>}
              </Select>
            </Field>
            <Field label="Publisher (optional)"><Input value={m.publisher} onChange={(e) => set("publisher", e.target.value)} /></Field>
            <Field label="Publication year"><Input value={m.publication_year} onChange={(e) => set("publication_year", e.target.value)} /></Field>
          </div>
          <Field label="Target readership" hint={<SugBtn show={!!sug?.target_audience && sug.target_audience !== m.target_audience} onClick={() => set("target_audience", sug!.target_audience)} text={sug?.target_audience} />}>
            <Input value={m.target_audience} onChange={(e) => set("target_audience", e.target.value)} />
          </Field>
          <Checkbox checked={m.adult_content} onChange={(v) => set("adult_content", v)} label="This book contains sexually explicit content (KDP 'adult content' flag)" />

          {sug?.notes?.length ? <div className="space-y-1 text-xs text-muted-foreground">{sug.notes.map((n, i) => <p key={i}>• {n}</p>)}</div> : null}
          {m.issues.length > 0 && <div className="space-y-2">{m.issues.map((i, k) => <IssueRow key={k} issue={i} />)}</div>}

          <div className="flex justify-end gap-2 border-t hairline pt-4">
            <Button variant="secondary" onClick={save} loading={saving} disabled={!dirty}>Save</Button>
            <Button onClick={approve} disabled={m.approved && !dirty}><Check /> {m.approved && !dirty ? "Approved" : "Save & approve metadata"}</Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function SugBtn({ show, onClick, text }: { show: boolean; onClick: () => void; text?: string }) {
  if (!show) return null;
  return (
    <button onClick={onClick} className="mt-1 flex max-w-full items-center gap-1 truncate text-left text-xs text-emerald-300 hover:text-emerald-200" title={text}>
      <Sparkles className="size-3 shrink-0" /> <span className="truncate">{text}</span>
    </button>
  );
}

/* ================================================================== cover */
interface Style { key: string; label: string; description: string; palette: Record<string, string> }
interface Params { style: string; title_scale: number; title_font: string | null; color_bg: string | null; color_accent: string | null; color_text: string | null; title: string | null; subtitle: string | null; author: string | null }

function CoverStudio() {
  const { pid, refresh, version } = useProject();
  const styles = useResource<{ styles: Style[]; fonts: string[] }>(`${P(pid)}/covers/styles`);
  const covers = useResource<CoverAsset[]>(`${P(pid)}/covers`);
  const [params, setParams] = React.useState<Params>({ style: "midnight", title_scale: 1, title_font: null, color_bg: null, color_accent: null, color_text: null, title: null, subtitle: null, author: null });
  const [preview, setPreview] = React.useState<string | null>(null);
  const [previewing, setPreviewing] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const fileInput = React.useRef<HTMLInputElement>(null);
  const toast = useToast();
  React.useEffect(() => void covers.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  // Live preview: re-render (debounced) whenever parameters or metadata change.
  React.useEffect(() => {
    let url: string | null = null;
    let cancelled = false;
    const t = window.setTimeout(async () => {
      setPreviewing(true);
      try {
        const blob = await api.post<Blob>(`${P(pid)}/covers/preview`, params);
        if (cancelled) return;
        url = URL.createObjectURL(blob);
        setPreview(url);
      } catch (e) {
        if (!cancelled) toast("error", errorText(e));
      } finally {
        if (!cancelled) setPreviewing(false);
      }
    }, 350);
    return () => {
      cancelled = true;
      window.clearTimeout(t);
      if (url) URL.revokeObjectURL(url);
    };
  }, [params, pid, version]); // eslint-disable-line react-hooks/exhaustive-deps

  const set = (k: keyof Params, v: unknown) => setParams((p) => ({ ...p, [k]: v }));

  const generate = async () => {
    setBusy(true);
    try {
      await api.post(`${P(pid)}/covers/generate`, params);
      toast("success", "Full-size cover generated (1600 × 2560 JPEG) and selected.");
      covers.refresh();
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const upload = async (f?: File) => {
    if (!f) return;
    const form = new FormData();
    form.append("file", f);
    setBusy(true);
    try {
      const c = await api.form<CoverAsset>(`${P(pid)}/covers/upload`, form);
      if (c.validation?.ok) toast("success", "Cover uploaded and selected");
      else toast("error", `Uploaded, but it does not meet KDP requirements: ${c.validation?.issues.map((i) => i.message).join("; ")}`);
      covers.refresh();
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  const select = async (c: CoverAsset) => {
    try {
      await api.post(`${P(pid)}/covers/${c.id}/select`);
      covers.refresh();
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const style = styles.data?.styles.find((s) => s.key === params.style);
  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle>Cover studio</CardTitle>
          <CardDescription>Rendered locally at KDP's recommended 1600 × 2560 px. Title and author come from your metadata unless overridden.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="grid grid-cols-[200px_1fr] gap-5">
            <div className="relative aspect-[1/1.6] overflow-hidden rounded-lg bg-navy-950 shadow-2xl ring-1 ring-white/10">
              {preview && <img src={preview} alt="Cover preview" className="h-full w-full object-cover" />}
              {previewing && <Loader2 className="absolute right-2 top-2 size-4 animate-spin text-white/70" />}
            </div>
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-2">
                {styles.data?.styles.map((s) => (
                  <button key={s.key} onClick={() => setParams((p) => ({ ...p, style: s.key, color_bg: null, color_accent: null, color_text: null }))} className={cn("flex items-center gap-2 rounded-lg border px-2.5 py-2 text-left text-xs transition-colors", params.style === s.key ? "border-emerald-400/50 bg-emerald-400/5" : "hairline hover:bg-white/[0.03]")}>
                    <span className="flex">
                      {[s.palette.bg, s.palette.accent, s.palette.text].map((c, i) => <span key={i} className="-ml-1 size-3.5 rounded-full ring-1 ring-black/40 first:ml-0" style={{ background: c }} />)}
                    </span>
                    {s.label}
                  </button>
                ))}
              </div>
              {style && <p className="text-xs text-muted-foreground">{style.description}</p>}
              <Field label={`Title size ${Math.round(params.title_scale * 100)}%`}>
                <input type="range" min={0.6} max={1.4} step={0.05} value={params.title_scale} onChange={(e) => set("title_scale", Number(e.target.value))} className="w-full accent-emerald-400" />
              </Field>
              <Field label="Title font">
                <Select value={params.title_font ?? ""} onChange={(e) => set("title_font", e.target.value || null)}>
                  <option value="">Style default</option>
                  {styles.data?.fonts.map((f) => <option key={f}>{f}</option>)}
                </Select>
              </Field>
              <div className="grid grid-cols-3 gap-2">
                {(["color_bg", "color_accent", "color_text"] as const).map((k) => (
                  <label key={k} className="text-[11px] text-muted-foreground">
                    {k.replace("color_", "")}
                    <input type="color" value={params[k] ?? style?.palette[k.replace("color_", "")] ?? "#000000"} onChange={(e) => set(k, e.target.value)} className="mt-1 block h-8 w-full cursor-pointer rounded border hairline bg-transparent" />
                  </label>
                ))}
              </div>
            </div>
          </div>
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">Override cover text (otherwise taken from metadata)</summary>
            <div className="mt-3 space-y-2">
              <Input placeholder="Title on cover" value={params.title ?? ""} onChange={(e) => set("title", e.target.value || null)} />
              <Input placeholder="Subtitle on cover" value={params.subtitle ?? ""} onChange={(e) => set("subtitle", e.target.value || null)} />
              <Input placeholder="Author on cover" value={params.author ?? ""} onChange={(e) => set("author", e.target.value || null)} />
            </div>
          </details>
          <div className="flex gap-2">
            <Button className="flex-1" onClick={generate} loading={busy}><Wand2 /> Generate full-size cover</Button>
            <input ref={fileInput} type="file" accept="image/jpeg,image/png,image/tiff" className="hidden" onChange={(e) => upload(e.target.files?.[0])} />
            <Button variant="outline" onClick={() => fileInput.current?.click()} disabled={busy}><ImagePlus /> Upload your own</Button>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle className="text-base">Your covers</CardTitle></CardHeader>
        <CardContent>
          {covers.data?.length === 0 && <p className="text-sm text-muted-foreground">No covers yet. Generate or upload one.</p>}
          <div className="grid grid-cols-3 gap-3">
            {covers.data?.map((c) => (
              <div key={c.id} className={cn("group relative overflow-hidden rounded-lg ring-1", c.selected ? "ring-2 ring-emerald-400" : "ring-white/10")}>
                <img src={`${F(pid)}/covers/${c.id}/image?thumb=1`} alt="" className="aspect-[1/1.6] w-full object-cover" />
                <div className="absolute inset-x-0 bottom-0 space-y-1 bg-gradient-to-t from-black/90 to-transparent p-2 text-[10px]">
                  <div>{c.width}×{c.height} · {formatBytes(c.size_bytes)}</div>
                  {c.validation && !c.validation.ok && <div className="text-red-300">{c.validation.issues.filter((i) => i.severity === "error").map((i) => i.message).join("; ")}</div>}
                  {c.validation?.issues.filter((i) => i.severity === "warning").map((i, k) => <div key={k} className="text-amber-200">{i.message}</div>)}
                  <div className="flex gap-1">
                    {c.selected ? <Badge className="text-[10px]">Selected</Badge> : c.validation?.ok && <Button size="sm" variant="secondary" className="h-6 px-2 text-[10px]" onClick={() => select(c)}>Use this</Button>}
                    <a href={`${F(pid)}/covers/${c.id}/image`} download className="ml-auto rounded bg-white/10 p-1 hover:bg-white/20" title="Download JPEG"><Download className="size-3" /></a>
                    {c.has_svg && <a href={`${F(pid)}/covers/${c.id}/svg`} download className="rounded bg-white/10 px-1 hover:bg-white/20" title="Download SVG">SVG</a>}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
