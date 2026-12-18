import * as React from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, CheckCircle2, CircleDashed, Info, Loader2, RotateCcw, XCircle } from "lucide-react";
import { api, P, type Issue, type Task } from "@/lib/api";
import { cn, formatDuration } from "@/lib/utils";
import { Button } from "./ui/button";
import { Badge, Progress } from "./ui/primitives";

export function Logo({ className }: { className?: string }) {
  return (
    <Link to="/" className={cn("group flex items-center gap-2.5", className)}>
      <span className="relative flex size-9 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-400/25 to-emerald-600/10 ring-1 ring-emerald-400/30">
        <svg viewBox="0 0 64 64" className="size-6">
          <path d="M18 16h20a8 8 0 0 1 8 8v24H26a8 8 0 0 1-8-8z" fill="none" stroke="#0f8a63" strokeWidth="4" strokeLinejoin="round" />
          <path d="M26 30l6 6 12-14" fill="none" stroke="#065f46" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </span>
      <span className="font-serif text-lg font-semibold tracking-tight">
        BookPilot <span className="text-emerald-300">AI</span>
      </span>
    </Link>
  );
}

/* ------------------------------------------------------------------ toasts */
type Toast = { id: number; kind: "success" | "error" | "info"; text: string };
const ToastCtx = React.createContext<(kind: Toast["kind"], text: string) => void>(() => {});

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = React.useState<Toast[]>([]);
  const push = React.useCallback((kind: Toast["kind"], text: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, kind, text }]);
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 9000 : 4500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed bottom-5 right-5 z-[60] flex w-[380px] flex-col gap-2">
        {toasts.map((t) => (
          <div key={t.id} className="glass pointer-events-auto flex items-start gap-3 rounded-xl px-4 py-3 text-sm animate-in slide-in-from-bottom-2">
            {t.kind === "success" ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-300" /> : t.kind === "error" ? <XCircle className="mt-0.5 size-4 shrink-0 text-red-300" /> : <Info className="mt-0.5 size-4 shrink-0 text-sky-300" />}
            <span className="leading-snug">{t.text}</span>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => React.useContext(ToastCtx);

export function errorText(e: unknown): string {
  const err = e as { detail?: unknown; message?: string };
  const d = err?.detail as { message?: string; checks?: { label: string; message: string }[]; issues?: { message: string }[] } | string | undefined;
  if (d && typeof d === "object") {
    const extra = d.checks?.map((c) => `${c.label}: ${c.message}`) ?? d.issues?.map((i) => i.message) ?? [];
    return [d.message, ...extra].filter(Boolean).join(" • ");
  }
  return (typeof d === "string" ? d : err?.message) || "Something went wrong";
}

/* ------------------------------------------------------------------ status */
const KDP_VARIANT: Record<string, "default" | "secondary" | "warning" | "destructive" | "info" | "gold"> = {
  not_connected: "secondary",
  awaiting_auth: "warning",
  authenticated: "info",
  ready_for_upload: "info",
  uploading: "info",
  awaiting_preview: "warning",
  awaiting_final_approval: "gold",
  submitted: "default",
  under_review: "default",
  published: "default",
  rejected: "destructive",
  failed: "destructive",
};
export function KdpBadge({ state, label }: { state: string; label?: string }) {
  return <Badge variant={KDP_VARIANT[state] ?? "secondary"}>{label ?? String(state ?? "").replace(/_/g, " ")}</Badge>;
}

export function TaskStatusIcon({ status, className }: { status: string; className?: string }) {
  const c = cn("size-4 shrink-0", className);
  if (status === "completed") return <CheckCircle2 className={cn(c, "text-emerald-300")} />;
  if (status === "running" || status === "pending") return <Loader2 className={cn(c, "animate-spin text-sky-300")} />;
  if (status === "failed" || status === "interrupted") return <XCircle className={cn(c, "text-red-300")} />;
  if (status === "cancelled") return <AlertTriangle className={cn(c, "text-amber-300")} />;
  return <CircleDashed className={cn(c, "text-muted-foreground")} />;
}

/** Live progress for a background task, with real counts only. */
export function TaskProgress({ task, pid, onChanged }: { task: Task | null | undefined; pid: string; onChanged?: () => void }) {
  const toast = useToast();
  const [busy, setBusy] = React.useState(false);
  if (!task) return null;
  const { current, total, label } = task.progress;
  const pct = current != null && total ? (current / total) * 100 : null;
  const act = async (kind: "resume" | "retry") => {
    setBusy(true);
    try {
      await api.post(`${P(pid)}/tasks/${task.id}/${kind}`);
      toast("info", kind === "resume" ? "Resuming from the last checkpoint" : "Restarting task");
      onChanged?.();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="rounded-xl border border-white/[0.06] bg-navy-950/40 p-4">
      <div className="flex items-center gap-3">
        <TaskStatusIcon status={task.status} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-medium">{task.name}</div>
          <div className="text-xs text-muted-foreground">
            {task.status === "running" && (label || "Working…")}
            {task.status === "pending" && "Queued"}
            {task.status === "completed" && `Completed${task.duration_s ? ` in ${formatDuration(task.duration_s)}` : ""}`}
            {(task.status === "failed" || task.status === "interrupted" || task.status === "cancelled") && (task.error || task.status)}
          </div>
        </div>
        {task.resumable && (
          <div className="flex gap-2">
            {task.has_checkpoint && (
              <Button size="sm" variant="secondary" loading={busy} onClick={() => act("resume")}>
                <RotateCcw /> Resume
              </Button>
            )}
            <Button size="sm" variant="outline" loading={busy} onClick={() => act("retry")}>
              Retry
            </Button>
          </div>
        )}
      </div>
      {(task.status === "running" || task.status === "pending") && (
        <div className="mt-3 flex items-center gap-3">
          <Progress value={pct} indeterminate={pct == null} />
          {pct != null && <span className="w-24 text-right font-mono text-xs text-muted-foreground">{current}/{total}</span>}
        </div>
      )}
    </div>
  );
}

export function EmptyState({ icon, title, children, action }: { icon: React.ReactNode; title: string; children?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-white/10 px-6 py-16 text-center">
      <div className="mb-4 flex size-12 items-center justify-center rounded-2xl bg-emerald-400/10 text-emerald-300 [&_svg]:size-6">{icon}</div>
      <h3 className="font-serif text-xl font-semibold">{title}</h3>
      {children && <div className="mt-2 max-w-md text-sm text-muted-foreground">{children}</div>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function IssueRow({ issue, action }: { issue: Issue | { severity: string; message: string; code?: string; location?: string | null; source?: string }; action?: React.ReactNode }) {
  const sev = issue.severity;
  return (
    <div className="flex items-start gap-3 rounded-lg border border-white/[0.05] bg-navy-950/40 px-3 py-2.5">
      {sev === "error" ? <XCircle className="mt-0.5 size-4 shrink-0 text-red-300" /> : sev === "warning" ? <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-300" /> : <Info className="mt-0.5 size-4 shrink-0 text-sky-300" />}
      <div className="min-w-0 flex-1 text-sm">
        <div className="leading-snug">{issue.message}</div>
        {("code" in issue && issue.code) || ("location" in issue && issue.location) ? (
          <div className="mt-1 flex flex-wrap gap-x-3 font-mono text-[11px] text-muted-foreground">
            {"code" in issue && issue.code && <span>{issue.code}</span>}
            {"source" in issue && issue.source && <span>{issue.source}</span>}
            {"location" in issue && issue.location && <span className="truncate">{issue.location}</span>}
          </div>
        ) : null}
      </div>
      {action}
    </div>
  );
}

export function PageHeader({ eyebrow, title, description, actions }: { eyebrow?: string; title: React.ReactNode; description?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow && <div className="mb-1 text-xs font-medium uppercase tracking-[0.18em] text-emerald-300/80">{eyebrow}</div>}
        <h1 className="font-serif text-3xl font-semibold">{title}</h1>
        {description && <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
