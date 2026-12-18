import * as React from "react";
import { Ban, CheckCircle2, CircleDashed, Clock3, Loader2, RotateCcw, XCircle } from "lucide-react";
import { api, P, type Activity, type Stage, type Task } from "@/lib/api";
import { useResource, withLiveProgress } from "@/lib/hooks";
import { cn, formatDuration, formatTime } from "@/lib/utils";
import { TaskStatusIcon, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Progress } from "@/components/ui/primitives";

export default function Timeline() {
  const { pid, workflow, version, lastEvent, refresh } = useProject();
  const activity = useResource<Activity[]>(`${P(pid)}/activity?limit=300`);
  const toast = useToast();
  React.useEffect(() => void activity.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!workflow) return <div className="h-96 animate-pulse rounded-2xl bg-white/[0.02]" />;

  const act = async (t: Task, kind: "resume" | "retry" | "cancel") => {
    if (kind === "cancel" && !confirm(`Cancel “${t.name}”? It stops at the next safe point.`)) return;
    try {
      await api.post(`${P(pid)}/tasks/${t.id}/${kind}`);
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const start = new Date(workflow.started_at).getTime();
  const tasks = [...workflow.tasks].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const failedStages = workflow.stages.filter((s) => s.status === "failed");

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Summary label="Completed stages" value={workflow.counts.completed} tone="emerald" />
        <Summary label="Pending stages" value={workflow.counts.pending} />
        <Summary label="Failed stages" value={workflow.counts.failed} tone={workflow.counts.failed ? "red" : undefined} />
        <Summary label="Estimated time left" value={workflow.running ? `~${workflow.estimated_remaining_minutes} min` : "—"} />
      </div>
      <p className="text-xs text-muted-foreground">{workflow.note}</p>

      <div className="grid gap-6 xl:grid-cols-[1fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>Stages</CardTitle>
            <CardDescription>Started {new Date(workflow.started_at).toLocaleString()} · times shown as offset from upload.</CardDescription>
          </CardHeader>
          <CardContent>
            <ol className="relative space-y-0 border-l border-white/10 pl-6">
              {workflow.stages.map((s) => <StageItem key={s.key} s={s} start={start} current={workflow.current_stage === s.key} onRetry={s.retry_task_id ? () => api.post(`${P(pid)}/tasks/${s.retry_task_id}/retry`).then(refresh).catch((e) => toast("error", errorText(e))) : undefined} />)}
            </ol>
          </CardContent>
        </Card>

        <div className="space-y-6">
          {failedStages.length > 0 && (
            <Card className="ring-1 ring-red-400/30">
              <CardHeader><CardTitle className="text-base text-red-200">Needs attention</CardTitle></CardHeader>
              <CardContent className="space-y-2 text-sm">
                {failedStages.map((s) => <div key={s.key}><b>{s.label}:</b> <span className="text-muted-foreground">{s.error}</span></div>)}
              </CardContent>
            </Card>
          )}
          <Card>
            <CardHeader><CardTitle className="text-base">Background tasks</CardTitle><CardDescription>Every processing job, with real durations. Interrupted jobs resume from their last checkpoint.</CardDescription></CardHeader>
            <CardContent className="space-y-2">
              {tasks.length === 0 && <p className="text-sm text-muted-foreground">No tasks yet.</p>}
              {tasks.map((raw) => {
                const t = withLiveProgress(raw, lastEvent)!;
                const live = t.status === "running" || t.status === "pending";
                const pct = t.progress.current != null && t.progress.total ? (t.progress.current / t.progress.total) * 100 : null;
                return (
                  <div key={t.id} className="rounded-lg border hairline bg-navy-950/40 p-3">
                    <div className="flex items-center gap-2.5">
                      <TaskStatusIcon status={t.status} />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm">{t.name}</div>
                        <div className="text-[11px] text-muted-foreground">
                          {t.started_at ? formatTime(t.started_at) : "queued"}
                          {t.completed_at && ` → ${formatTime(t.completed_at)}`}
                          {t.duration_s != null && ` · ${formatDuration(t.duration_s)}`}
                          {t.attempts > 1 && ` · attempt ${t.attempts}`}
                        </div>
                      </div>
                      <Badge variant={t.status === "completed" ? "default" : t.status === "failed" || t.status === "interrupted" ? "destructive" : "secondary"}>{t.status}</Badge>
                      {t.resumable && t.has_checkpoint && <Button size="sm" variant="ghost" onClick={() => act(t, "resume")}><RotateCcw /> Resume</Button>}
                      {t.resumable && <Button size="sm" variant="ghost" onClick={() => act(t, "retry")}>Retry</Button>}
                      {live && <Button size="icon" variant="ghost" title="Cancel" onClick={() => act(t, "cancel")}><Ban /></Button>}
                    </div>
                    {live && <div className="mt-2 flex items-center gap-2"><Progress value={pct} indeterminate={pct == null} /><span className="w-36 truncate text-right text-[11px] text-muted-foreground">{t.progress.label}</span></div>}
                    {t.error && <div className="mt-2 text-xs text-red-200">{t.error}</div>}
                  </div>
                );
              })}
            </CardContent>
          </Card>
        </div>
      </div>

      <Card>
        <CardHeader><CardTitle className="text-base">Activity log</CardTitle></CardHeader>
        <CardContent>
          <div className="max-h-[60vh] overflow-y-auto font-mono text-xs">
            {(activity.data ?? []).map((a) => (
              <div key={a.id} className="flex gap-3 border-b border-white/[0.03] py-1.5">
                <span className="w-20 shrink-0 text-muted-foreground">{formatTime(a.created_at)}</span>
                <span className={cn("w-14 shrink-0", a.level === "error" ? "text-red-300" : a.level === "warning" ? "text-amber-300" : "text-emerald-300/70")}>{a.level}</span>
                <span className="w-28 shrink-0 truncate text-muted-foreground">{a.stage ?? ""}</span>
                <span className="min-w-0 flex-1 whitespace-pre-wrap break-words font-sans text-[13px]">{a.message}</span>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function Summary({ label, value, tone }: { label: string; value: React.ReactNode; tone?: "emerald" | "red" }) {
  return (
    <div className="glass rounded-2xl p-4">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={cn("mt-1 font-serif text-3xl", tone === "emerald" && "text-emerald-300", tone === "red" && "text-red-300")}>{value}</div>
    </div>
  );
}

function StageItem({ s, start, current, onRetry }: { s: Stage; start: number; current: boolean; onRetry?: () => void }) {
  const offset = (iso: string | null) => (iso ? `+${formatDuration((new Date(iso).getTime() - start) / 1000)}` : null);
  const dur = s.started_at && s.completed_at ? (new Date(s.completed_at).getTime() - new Date(s.started_at).getTime()) / 1000 : null;
  return (
    <li className="relative pb-5 last:pb-0">
      <span className="absolute -left-[33px] top-0.5 flex size-4 items-center justify-center rounded-full bg-navy-900">
        {s.status === "completed" ? <CheckCircle2 className="size-4 text-emerald-300" /> : s.status === "failed" ? <XCircle className="size-4 text-red-300" /> : s.status === "in_progress" || current ? <Loader2 className="size-4 animate-spin text-sky-300" /> : <CircleDashed className="size-4 text-muted-foreground" />}
      </span>
      <div className="flex flex-wrap items-baseline gap-x-3">
        <span className={cn("text-sm", s.status === "pending" && !current && "text-muted-foreground")}>{s.label}</span>
        <span className="flex items-center gap-1 text-[11px] text-muted-foreground"><Clock3 className="size-3" /> est. {s.estimate_minutes} min</span>
        {s.kind === "user" && <Badge variant="secondary" className="text-[10px]">your review</Badge>}
        {s.completed_at && <span className="ml-auto font-mono text-[11px] text-emerald-300/70">{offset(s.completed_at)}{dur != null && dur >= 1 && ` (${formatDuration(dur)})`}</span>}
      </div>
      {s.error && <div className="mt-1 text-xs text-red-200">{s.error} {onRetry && <button onClick={onRetry} className="ml-1 text-emerald-300 hover:underline">Retry</button>}</div>}
      {current && s.status !== "completed" && <div className="mt-1 text-[11px] text-muted-foreground">{s.estimate_basis}</div>}
    </li>
  );
}
