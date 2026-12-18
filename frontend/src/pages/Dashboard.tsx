import { Link } from "react-router-dom";
import { AlertTriangle, BookOpenText, CheckCircle2, Cpu, Loader2, Plus, Rocket, Timer, XCircle } from "lucide-react";
import { fileUrl, type Activity, type Health, type ProjectSummary } from "@/lib/api";
import { useBackend } from "@/lib/backend";
import { useDebounced, useLiveEvents, useResource } from "@/lib/hooks";
import { cn, formatDuration, relativeTime } from "@/lib/utils";
import { EmptyState, KdpBadge, PageHeader } from "@/components/common";
import { Button } from "@/components/ui/button";
import { TagoreQuote } from "@/components/breeze";
import { Card, CardContent, CardHeader, CardTitle, Progress, Stat } from "@/components/ui/primitives";

interface DashboardData {
  projects: ProjectSummary[];
  stats: { total: number; active: number; processing: number; attention: number; submitted: number; published: number; under_target: number; avg_minutes_to_submit: number | null };
}

const SUBMITTED = new Set(["submitted", "under_review", "published", "rejected"]);

export default function Dashboard() {
  const dash = useResource<DashboardData>("/api/dashboard");
  const activity = useResource<Activity[]>("/api/activity?limit=25");
  const health = useResource<Health>("/api/health");
  const offline = useBackend() === "offline";
  const refresh = useDebounced(() => {
    dash.refresh();
    activity.refresh();
  }, 600);
  useLiveEvents("*", (e) => e.type !== "task.progress" && refresh());

  const projects = dash.data?.projects ?? [];
  const groups = {
    active: projects.filter((p) => !SUBMITTED.has(p.kdp_state) && !p.has_failed_task),
    attention: projects.filter((p) => p.has_failed_task && !SUBMITTED.has(p.kdp_state)),
    done: projects.filter((p) => SUBMITTED.has(p.kdp_state)),
  };
  const s = dash.data?.stats;

  return (
    <main className="container py-10">
      <PageHeader
        eyebrow="Publishing desk"
        title="Your books"
        description="Every project, its live 120-minute timer, and where it stands with Amazon KDP."
        actions={
          <Button asChild>
            <Link to="/new"><Plus /> Create new book</Link>
          </Button>
        }
      />
      <div className="mb-8 grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="In progress" value={s?.active ?? "—"} icon={<BookOpenText />} />
        <Stat label="Processing now" value={s?.processing ?? "—"} icon={<Loader2 />} />
        <Stat label="Need attention" value={s?.attention ?? "—"} icon={<AlertTriangle />} />
        <Stat label="Submitted to KDP" value={s?.submitted ?? "—"} sub={s ? `${s.published} live on Amazon` : undefined} icon={<Rocket />} />
        <Stat label="Avg. time to submit" value={s?.avg_minutes_to_submit != null ? `${s.avg_minutes_to_submit} min` : "—"} sub={s && s.submitted ? `${s.under_target}/${s.submitted} within 120 min` : "no submissions yet"} icon={<Timer />} />
      </div>

      <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
        <div className="space-y-8">
          {offline ? (
            <EmptyState icon={<BookOpenText />} title="Not connected">
              Your books are stored on the PC that runs BookPilot, so they can't be shown here.
            </EmptyState>
          ) : !dash.loading && projects.length === 0 ? (
            <EmptyState icon={<BookOpenText />} title="No books yet" action={<Button asChild><Link to="/new"><Plus /> Upload your first PDF</Link></Button>}>
              Upload a PDF manuscript you hold the rights to. Extraction starts immediately and the 120-minute timer begins.
            </EmptyState>
          ) : (
            <>
              <ProjectGroup title="Needs attention" items={groups.attention} tone="attention" />
              <ProjectGroup title="In progress" items={groups.active} />
              <ProjectGroup title="Submitted & published" items={groups.done} />
            </>
          )}
        </div>
        <div className="space-y-6">
          <TagoreQuote variant="card" />
          <SystemStatus health={health.data} />
          <Card>
            <CardHeader><CardTitle>Recent activity</CardTitle></CardHeader>
            <CardContent className="space-y-3">
              {(activity.data ?? []).slice(0, 14).map((a) => (
                <div key={a.id} className="flex gap-2.5 text-sm">
                  <span className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", a.level === "error" ? "bg-red-400" : a.level === "warning" ? "bg-amber-400" : "bg-emerald-400")} />
                  <div className="min-w-0">
                    <div className="leading-snug">{a.message}</div>
                    <div className="text-xs text-muted-foreground">{relativeTime(a.created_at)}</div>
                  </div>
                </div>
              ))}
              {activity.data?.length === 0 && <p className="text-sm text-muted-foreground">Nothing yet.</p>}
            </CardContent>
          </Card>
        </div>
      </div>
    </main>
  );
}

function ProjectGroup({ title, items, tone }: { title: string; items: ProjectSummary[]; tone?: "attention" }) {
  if (!items.length) return null;
  return (
    <section>
      <h2 className={cn("mb-3 text-xs font-medium uppercase tracking-[0.18em]", tone === "attention" ? "text-amber-300" : "text-muted-foreground")}>{title} · {items.length}</h2>
      <div className="grid gap-3 md:grid-cols-2">
        {items.map((p) => <ProjectCard key={p.id} p={p} />)}
      </div>
    </section>
  );
}

function ProjectCard({ p }: { p: ProjectSummary }) {
  const t = p.timer;
  const elapsed = t.running ? (Date.now() - new Date(t.started_at).getTime()) / 1000 : t.elapsed_seconds;
  const pct = Math.min(100, (p.stage_counts.completed / 13) * 100);
  return (
    <Link to={`/projects/${p.id}/${p.kdp_state !== "not_connected" ? "publish" : "analysis"}`} className="glass group flex gap-4 rounded-2xl p-4 transition-all hover:-translate-y-0.5 hover:ring-1 hover:ring-emerald-400/30">
      <div className="flex h-24 w-16 shrink-0 items-center justify-center overflow-hidden rounded-md bg-navy-800 ring-1 ring-white/10">
        {p.cover_id ? <img src={fileUrl(`/api/projects/${p.id}/covers/${p.cover_id}/image?thumb=1`)} alt="" className="h-full w-full object-cover" /> : <BookOpenText className="size-5 text-muted-foreground" />}
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <h3 className="truncate font-serif text-lg font-semibold">{p.title}</h3>
          {p.has_running_task && <Loader2 className="size-4 shrink-0 animate-spin text-sky-300" />}
          {p.has_failed_task && <XCircle className="size-4 shrink-0 text-red-300" />}
          {p.kdp_state === "published" && <CheckCircle2 className="size-4 shrink-0 text-emerald-300" />}
        </div>
        <div className="text-xs text-muted-foreground">{p.author || p.original_filename} · {p.page_count ?? "?"} pages</div>
        <div className="mt-3 flex items-center gap-2">
          <KdpBadge state={p.kdp_state} label={p.kdp_state_label} />
          <span className="ml-auto font-mono text-xs text-muted-foreground">{t.running ? formatDuration(elapsed) : `done in ${formatDuration(t.elapsed_seconds)}`}</span>
        </div>
        <Progress value={pct} className="mt-3" />
        <div className="mt-1 text-[11px] text-muted-foreground">{p.stage_counts.completed} of 13 stages complete</div>
      </div>
    </Link>
  );
}

function SystemStatus({ health }: { health: Health | null }) {
  const rows: [string, boolean | undefined, string][] = health
    ? [
        ["Tesseract OCR", health.tesseract.available, health.tesseract.version ?? health.tesseract.error ?? ""],
        ["EPUBCheck", health.epubcheck.available, health.epubcheck.version ?? health.epubcheck.reason ?? ""],
        ["Browser automation", health.playwright.available, health.playwright.available ? "Chromium ready" : health.playwright.reason ?? ""],
        ["Local AI (Ollama)", health.ollama.available && health.ollama.model_installed, health.ollama.available ? (health.ollama.model_installed ? health.ollama.model : health.ollama.hint ?? "") : "optional · rule-based fallback active"],
        ["Kindle Previewer", health.kindle_previewer.available, health.kindle_previewer.available ? "installed" : "optional"],
      ]
    : [];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2"><Cpu className="size-4 text-emerald-300" /> Local toolchain</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2.5">
        {!health && <p className="text-sm text-muted-foreground">Checking…</p>}
        {rows.map(([name, ok, note]) => (
          <div key={name} className="flex items-start gap-2.5 text-sm">
            {ok ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-300" /> : <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-300" />}
            <div className="min-w-0">
              <div>{name}</div>
              <div className="truncate text-xs text-muted-foreground" title={note}>{note}</div>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
