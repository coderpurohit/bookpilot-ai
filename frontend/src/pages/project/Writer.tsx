import * as React from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, BookOpenText, CheckCircle2, Cpu, PenLine, RefreshCw, Sparkles } from "lucide-react";
import { api, P, type WriterPlan, type WriterState } from "@/lib/api";
import { useResource, withLiveProgress } from "@/lib/hooks";
import { EmptyState, TaskProgress, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Field, Input, Progress, Stat, Textarea } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

export default function Writer() {
  const { pid, version, lastEvent, refresh: refreshProject } = useProject();
  const res = useResource<WriterState>(`${P(pid)}/writer`);
  const toast = useToast();
  const [busy, setBusy] = React.useState<string | null>(null);
  const w = res.data;
  React.useEffect(() => void res.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  const active = [w?.plan_book_task, w?.write_book_task, w?.finish_written_book_task].some((t) => t && (t.status === "running" || t.status === "pending"));
  React.useEffect(() => {
    if (!active) return;
    const id = setInterval(() => res.refresh(), 3000);
    return () => clearInterval(id);
  }, [active]); // eslint-disable-line react-hooks/exhaustive-deps

  const call = async (key: string, fn: () => Promise<unknown>, ok?: string) => {
    setBusy(key);
    try {
      await fn();
      if (ok) toast("success", ok);
      await res.refresh();
      refreshProject();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(null);
    }
  };

  if (!w) return null;
  if (w.mode !== "write") {
    return <EmptyState icon={<PenLine />} title="This project publishes an existing manuscript">Writer mode is chosen when you upload a PDF as source material.</EmptyState>;
  }
  const plan = w.plan;
  const planTask = withLiveProgress(w.plan_book_task ?? null, lastEvent);
  const writeTask = withLiveProgress(w.write_book_task ?? null, lastEvent);
  const finishTask = withLiveProgress(w.finish_written_book_task ?? null, lastEvent);

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
      <div className="space-y-6">
        {!w.model_ready && (
          <Card className="border-amber-400/40">
            <CardContent className="flex items-start gap-3 pt-5 text-sm">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-300" />
              <div>
                <div className="font-medium text-amber-200">The local writing model “{w.model}” is not available</div>
                <div className="mt-1 text-muted-foreground">Start Ollama and pull the model (or pick an installed one on the right), then click “Plan again”:</div>
                <code className="mt-2 block rounded bg-black/40 px-2 py-1 text-xs">ollama pull {w.model}</code>
              </div>
            </CardContent>
          </Card>
        )}

        <TaskProgress task={planTask} pid={pid} onChanged={res.refresh} />

        {!plan && planTask?.status !== "running" && planTask?.status !== "pending" && (
          <EmptyState icon={<Sparkles />} title="No book plan yet" action={<Button loading={busy === "plan"} onClick={() => call("plan", () => api.post(`${P(pid)}/writer/plan`))}><Sparkles /> Plan the book</Button>}>
            The plan is drafted automatically once the PDF has been read.
          </EmptyState>
        )}

        {plan && !plan.approved && <PlanEditor pid={pid} plan={plan} w={w} busy={busy} call={call} />}

        {plan?.approved && (
          <>
            <TaskProgress task={writeTask} pid={pid} onChanged={res.refresh} />
            <WritingProgress pid={pid} w={w} />
            <TaskProgress task={finishTask} pid={pid} onChanged={res.refresh} />
            {w.report && <Finished pid={pid} w={w} busy={busy} call={call} finishing={finishTask?.status === "running" || finishTask?.status === "pending"} />}
          </>
        )}
      </div>
      <div className="space-y-4">
        <ModelPicker pid={pid} w={w} locked={!!plan?.approved || active} busy={busy} call={call} />
        <SideInfo w={w} />
      </div>
    </div>
  );
}

function PlanEditor({ pid, plan, w, busy, call }: { pid: string; plan: WriterPlan; w: WriterState; busy: string | null; call: (k: string, fn: () => Promise<unknown>, ok?: string) => void }) {
  const [title, setTitle] = React.useState(plan.title);
  const [subtitle, setSubtitle] = React.useState(plan.subtitle);
  const [premise, setPremise] = React.useState(plan.premise);
  const [chapters, setChapters] = React.useState(plan.chapters);
  React.useEffect(() => {
    setTitle(plan.title);
    setSubtitle(plan.subtitle);
    setPremise(plan.premise);
    setChapters(plan.chapters);
  }, [plan]);
  const est = plan.estimate;
  const over = est.minutes != null && est.minutes > plan.budget_minutes;
  const setCh = (i: number, k: "title" | "goal", v: string) => setChapters((cs) => cs.map((c, j) => (j === i ? { ...c, [k]: v } : c)));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><BookOpenText className="size-5 text-emerald-300" /> Book plan — approve to start writing</CardTitle>
        <CardDescription>
          {w.settings?.source === "topic" ? <>Drafted from your topic <b className="text-foreground">“{w.settings.topic}”</b> by {plan.model}.</> : <>Drafted from your PDF by {plan.model}.</>} Edit anything; the model writes exactly this structure.
        </CardDescription>
        {w.settings?.source === "topic" && (
          <div className="mt-2 rounded-lg border border-amber-400/30 bg-amber-400/5 p-2.5 text-xs text-amber-100/90">
            No source material: the model writes from reflection and general knowledge and is told not to state statistics, studies, quotations or named people. Check every claim before publishing.
          </div>
        )}
      </CardHeader>
      <CardContent className="space-y-5">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Title"><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
          <Field label="Subtitle"><Input value={subtitle} onChange={(e) => setSubtitle(e.target.value)} /></Field>
        </div>
        <Field label="Central idea"><Textarea rows={2} value={premise} onChange={(e) => setPremise(e.target.value)} /></Field>
        <div className="space-y-3">
          {chapters.map((c, i) => (
            <div key={i} className="rounded-xl border hairline bg-navy-950/40 p-3">
              <div className="flex items-center gap-2">
                <span className="w-6 text-right font-mono text-xs text-muted-foreground">{i + 1}</span>
                <Input value={c.title} onChange={(e) => setCh(i, "title", e.target.value)} className="font-medium" />
              </div>
              <div className="mt-2 pl-8">
                <Input value={c.goal} onChange={(e) => setCh(i, "goal", e.target.value)} className="text-sm" placeholder="What this chapter does" />
                <ul className="mt-2 space-y-0.5 text-xs text-muted-foreground">
                  {c.sections.map((s, j) => <li key={j}>• <span className="text-foreground/80">{s.heading}</span>{s.point && s.point !== s.heading ? ` — ${s.point}` : ""}</li>)}
                </ul>
              </div>
            </div>
          ))}
        </div>

        <div className={cn("rounded-xl border p-3 text-sm", over ? "border-amber-400/40 bg-amber-400/5" : "border-emerald-400/30 bg-emerald-400/5")}>
          <div className="font-medium">
            ≈{est.words.toLocaleString()} words · ~{est.pages} pages · this computer writes ~{est.tokens_per_s ?? "?"} tokens/s
            {est.minutes != null && <> → about <b>{Math.round(est.minutes)} min</b> of writing</>}
          </div>
          {over && (
            <div className="mt-1 text-amber-200">
              That exceeds the {plan.budget_minutes}-minute writing budget inside the 120-minute target.
              {plan.suggested_length ? <> The <b>{w.lengths?.[plan.suggested_length]?.label}</b> length fits.</> : " A faster computer or a GPU would help."}
              {" "}You can still go ahead; the timer is a target, not a limit.
            </div>
          )}
          <div className="mt-2 flex flex-wrap gap-2">
            {Object.entries(w.lengths ?? {}).map(([k, l]) => (
              <Button key={k} size="sm" variant={w.settings?.length === k ? "secondary" : "ghost"} disabled={busy != null}
                onClick={() => call("len", async () => { await api.put(`${P(pid)}/writer/settings`, { length: k }); await api.post(`${P(pid)}/writer/plan`); }, `Re-planning as “${l.label}”`)}>
                {l.label} · {Math.round(l.words / 1000)}k words
              </Button>
            ))}
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button size="lg" loading={busy === "approve"} onClick={() => call("approve", () => api.post(`${P(pid)}/writer/approve`, { title, subtitle, premise, chapters }), "Plan approved — writing started")}>
            <PenLine /> Approve plan & write the book
          </Button>
          <Button size="lg" variant="ghost" loading={busy === "plan"} onClick={() => call("plan", () => api.post(`${P(pid)}/writer/plan`), "Drafting a new plan")}>
            <RefreshCw /> Plan again
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function WritingProgress({ pid, w }: { pid: string; w: WriterState }) {
  const pr = w.progress;
  const chs = pr?.chapters ?? [];
  const current = Math.max(0, chs.findIndex((c) => c.done < c.sections));
  const latest = chs.reduce((acc, c, i) => (c.done > 0 ? i : acc), -1);
  const [preview, setPreview] = React.useState<{ title: string; text: string } | null>(null);
  React.useEffect(() => {
    if (latest < 0) return;
    api.get<{ title: string; text: string }>(`${P(pid)}/writer/chapters/${latest}`).then(setPreview).catch(() => undefined);
  }, [latest, pr?.sections_done, pid]);
  if (!pr || !pr.sections_total) return null;
  const pct = (pr.sections_done / pr.sections_total) * 100;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Writing — {pr.sections_done} of {pr.sections_total} sections</CardTitle>
        <CardDescription>
          {pr.words.toLocaleString()} words so far{pr.tokens_per_s ? ` · ${pr.tokens_per_s} tokens/s` : ""}
          {pr.minutes_remaining != null ? ` · about ${Math.ceil(pr.minutes_remaining)} min left` : ""}. Each section is saved as soon as it is written; an interruption resumes from there.
          {pr.tokens_per_s != null && pr.tokens_per_s > 0 && pr.tokens_per_s < 9 && (
            <span className="mt-2 block rounded-lg bg-amber-500/10 px-3 py-2 text-amber-200">
              Your computer is writing slower than usual ({pr.tokens_per_s} tokens/s; 12–20 is normal for this model). To speed it up: plug in the charger, set Windows power mode to “Best performance”, and close other heavy apps and browser tabs.
            </span>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <Progress value={pct} />
        <div className="grid gap-1.5 text-sm sm:grid-cols-2">
          {chs.map((c, i) => (
            <div key={i} className={cn("flex items-center gap-2", i === current && c.done < c.sections ? "text-foreground" : "text-muted-foreground")}>
              {c.done === c.sections ? <CheckCircle2 className="size-4 text-emerald-300" /> : <span className="w-4 text-center font-mono text-xs">{i + 1}</span>}
              <span className="truncate">{c.title}</span>
              <span className="ml-auto font-mono text-xs">{c.done}/{c.sections}</span>
            </div>
          ))}
        </div>
        {preview?.text && (
          <div className="max-h-72 overflow-y-auto rounded-xl border hairline bg-navy-950/50 p-4 font-serif text-[15px] leading-relaxed text-foreground/90">
            <div className="mb-2 font-sans text-xs uppercase tracking-wide text-muted-foreground">Live preview · {preview.title}</div>
            {preview.text.split(/\n\n+/).slice(-6).map((p, i) => <p key={i} className="mb-3">{p}</p>)}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function Finished({ pid, w, busy, call, finishing }: { pid: string; w: WriterState; busy: string | null; call: (k: string, fn: () => Promise<unknown>, ok?: string) => void; finishing: boolean }) {
  const r = w.report!;
  return (
    <Card className="border-emerald-400/40">
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><CheckCircle2 className="size-5 text-emerald-300" /> The book is written</CardTitle>
        <CardDescription>{r.chapters} chapters · {r.words.toLocaleString()} words (~{Math.round(r.words / 250)} pages). It is now in the Manuscript Studio, where you can read and edit every chapter.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {r.copied.length > 0 && (
          <div className="rounded-xl border border-amber-400/40 bg-amber-400/5 p-3 text-sm">
            <div className="font-medium text-amber-200">{r.copied.length} chapter(s) repeat 12+ words of your source verbatim</div>
            <div className="mt-1 text-muted-foreground">Fine if the source is your own writing; otherwise rephrase them in the Studio. e.g. “{r.copied[0].examples[0]}” (chapter {r.copied[0].chapter})</div>
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="secondary"><Link to={`/projects/${pid}/studio`}>Read & edit the manuscript <ArrowRight /></Link></Button>
          <Button loading={busy === "approve-all"} disabled={finishing}
            onClick={() => call("approve-all", async () => {
              await api.post(`${P(pid)}/manuscript/approve`, { acknowledge_missing: true });
              await api.post(`${P(pid)}/metadata/approve`);
            }, "Manuscript and metadata approved — continue on Quality / Publish")}>
            <CheckCircle2 /> Approve book & metadata
          </Button>
          <Button asChild variant="ghost"><Link to={`/projects/${pid}/publish`}>Go to Publish <ArrowRight /></Link></Button>
        </div>
        {finishing && <p className="text-xs text-muted-foreground">Preparing description, cover and EPUB… approval unlocks when that finishes.</p>}
      </CardContent>
    </Card>
  );
}

function ModelPicker({ pid, w, locked, busy, call }: { pid: string; w: WriterState; locked: boolean; busy: string | null; call: (k: string, fn: () => Promise<unknown>, ok?: string) => void }) {
  const installed = new Map((w.installed_models ?? []).map((m) => [m.name.replace(/:latest$/, ""), m]));
  const names = Array.from(new Set([...(w.writer_models ?? []).map((m) => m.name), ...installed.keys()]));
  const note = new Map((w.writer_models ?? []).map((m) => [m.name, m]));
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Cpu className="size-4" /> Writing model</CardTitle>
        <CardDescription>{locked ? "Fixed while this book is being written." : "Smaller = faster and lighter on RAM; larger = better prose. Changing it re-plans the book and re-measures speed."}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        {names.map((n) => {
          const inst = installed.get(n);
          const info = note.get(n);
          const current = n === w.model;
          return (
            <div key={n} className={cn("rounded-lg border p-2.5 text-sm", current ? "border-emerald-400/50 bg-emerald-400/5" : "hairline")}>
              <div className="flex items-center gap-2">
                <span className="font-mono text-xs">{n}</span>
                {current && <Badge>in use</Badge>}
                <span className="ml-auto text-xs text-muted-foreground">{inst ? `${inst.size_gb} GB · installed` : info ? `${info.download} · not installed` : ""}</span>
              </div>
              {info && <div className="mt-1 text-xs text-muted-foreground">{info.note}</div>}
              {!current && !locked && (inst ? (
                <Button size="sm" variant="ghost" className="mt-1" disabled={busy != null}
                  onClick={() => call("model", async () => { await api.put(`${P(pid)}/writer/settings`, { model: n }); await api.post(`${P(pid)}/writer/plan`); }, `Re-planning with ${n}`)}>
                  Use this model
                </Button>
              ) : (
                <code className="mt-1 block rounded bg-black/40 px-2 py-1 text-[11px]">ollama pull {n}</code>
              ))}
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}

function SideInfo({ w }: { w: WriterState }) {
  const s = w.settings;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><CardTitle className="flex items-center gap-2 text-base"><Cpu className="size-4" /> Writing setup</CardTitle></CardHeader>
        <CardContent className="grid grid-cols-2 gap-3 text-sm">
          <Stat label="Model" value={<span className="text-sm">{w.model}</span>} />
          <Stat label="Status" value={<Badge variant={w.model_ready ? "default" : "warning"}>{w.model_ready ? "ready" : "not available"}</Badge>} />
          <Stat label="Length" value={<span className="text-sm">{w.lengths?.[s?.length ?? ""]?.label}</span>} />
          <Stat label="Tone" value={<span className="text-sm capitalize">{s?.tone}</span>} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle className="text-base">How the writer works</CardTitle></CardHeader>
        <CardContent className="space-y-2 text-sm text-muted-foreground">
          <p>• {w.settings?.source === "topic" ? "Written from your topic: reflection and practical insight, with no invented facts, figures or quotations." : "Your PDF is the source: facts, names and figures in the book come only from it."}</p>
          <p>• One section (~650 words) per model call, with the plan, earlier chapter summaries and the most relevant passages of your PDF — small local models stay coherent this way.</p>
          <p>• Every section is saved immediately; a crash or restart resumes where it stopped.</p>
          <p>• Afterwards an originality check flags long runs copied from the source.</p>
          <p>• Runs on your computer with Ollama: no API costs. Pick the model size that suits your computer above.</p>
        </CardContent>
      </Card>
    </div>
  );
}
