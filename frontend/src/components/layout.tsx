import * as React from "react";
import { NavLink, Outlet, useLocation, useNavigate, useOutletContext, useParams } from "react-router-dom";
import { ErrorBoundary } from "./ErrorBoundary";
import { motion } from "framer-motion";
import { BookOpenText, Check, Clock3, FileSearch, Gauge, LayoutDashboard, LogOut, Palette, PenLine, Plus, Rocket, ScrollText, ShieldCheck, Wifi, WifiOff } from "lucide-react";
import { api, F, P, type ProjectDetail, type Workflow } from "@/lib/api";
import { useDebounced, useLiveEvents, useNow, useResource, type LiveEvent } from "@/lib/hooks";
import { IS_LOCAL, isSignedIn, REPO_URL, signIn, signOut, useBackend } from "@/lib/backend";
import { cn, formatDuration } from "@/lib/utils";
import { KdpBadge, Logo, errorText } from "./common";
import { Input } from "./ui/primitives";
import { BreezeBackground, BreezeFooter } from "./breeze";
import { Button } from "./ui/button";

export function AppShell() {
  const loc = useLocation();
  const landing = loc.pathname === "/";
  const backend = useBackend();
  return (
    <div className="relative flex min-h-screen flex-col">
      <BreezeBackground />
      <header className={cn("sticky top-0 z-40 border-b hairline", landing ? "border-transparent bg-navy-950/20 backdrop-blur-md" : "bg-navy-950/55 backdrop-blur-2xl")}>
        <div className="container flex h-16 items-center justify-between">
          <Logo />
          <nav className="flex items-center gap-1">
            <NavLink to="/dashboard" className={({ isActive }) => cn("flex items-center gap-2 rounded-full px-2 py-2 text-sm text-muted-foreground transition-colors hover:text-foreground sm:px-4", isActive && "bg-white/[0.06] text-foreground ring-1 ring-white/10")}>
              <LayoutDashboard className="size-4" /> <span className="sr-only sm:not-sr-only">Dashboard</span>
            </NavLink>
            <Button asChild size="sm" className="ml-2 rounded-full px-4">
              <NavLink to="/new">
                <Plus /> New book
              </NavLink>
            </Button>
            {backend === "online" && isSignedIn() && (
              <Button size="sm" variant="ghost" className="ml-1 rounded-full" onClick={() => void signOut()}><LogOut /> <span className="sr-only sm:not-sr-only">Sign out</span></Button>
            )}
          </nav>
        </div>
      </header>
      <BackendBanner />
      <div className="flex-1"><ErrorBoundary resetKey={loc.pathname}>{landing || backend === "online" || backend === "offline" || IS_LOCAL && backend === "checking" ? <Outlet /> : backend === "login" ? <SignIn /> : (
          <main className="container flex justify-center py-20 text-sm text-muted-foreground">Connecting to BookPilot…</main>
        )}</ErrorBoundary></div>
      <BreezeFooter />
    </div>
  );
}

function SignIn() {
  const [password, setPassword] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await signIn(password);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  return (
    <main className="container flex justify-center py-20">
      <form onSubmit={submit} className="glass w-full max-w-sm space-y-4 rounded-2xl border border-white/10 p-6">
        <h1 className="font-serif text-2xl">Sign in to BookPilot</h1>
        <p className="text-sm text-muted-foreground">This BookPilot runs on its owner's PC. Enter the password you were given.</p>
        <Input type="password" aria-label="Password" autoFocus autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        {error && <p role="alert" className="text-sm text-red-200">{error}</p>}
        <Button type="submit" className="w-full" loading={busy} disabled={!password}>Sign in</Button>
      </form>
    </main>
  );
}

/** Says why nothing works when the page is open but no BookPilot backend answers. */
function BackendBanner() {
  if (useBackend() !== "offline") return null;
  return (
    <div role="status" className="relative z-30 border-b border-amber-400/30 bg-amber-500/15 backdrop-blur-md">
      <div className="container flex items-start gap-3 py-3 text-sm text-amber-100">
        <WifiOff className="mt-0.5 size-4 shrink-0" />
        {IS_LOCAL ? (
          <p>BookPilot isn't running on this PC. Start it with <code>scripts\start.ps1</code>; this page reconnects by itself.</p>
        ) : (
          <p>
            <strong>This is the BookPilot interface only.</strong> Making and publishing books needs the BookPilot app running on the author's PC
            (it runs OCR, EPUBCheck, the local AI model and the Amazon KDP browser). To run it yourself, see the{" "}
            <a href={`${REPO_URL}#readme`} target="_blank" rel="noreferrer" className="font-medium underline underline-offset-2">GitHub README</a>.
            If this worked a moment ago, wait a minute and reload the page.
          </p>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ project layout */
export interface ProjectCtx {
  pid: string;
  project: ProjectDetail | null;
  workflow: Workflow | null;
  refresh: () => void;
  version: number;
  lastEvent: LiveEvent | null;
}

export const useProject = () => useOutletContext<ProjectCtx>();

const TABS = [
  { to: "analysis", label: "Analysis", icon: FileSearch, stages: ["upload", "analysis", "structuring"] },
  { to: "writer", label: "Writer", icon: PenLine, stages: ["structuring"], writeOnly: true },
  { to: "studio", label: "Manuscript", icon: BookOpenText, stages: ["manuscript_review"] },
  { to: "design", label: "Cover & Metadata", icon: Palette, stages: ["metadata", "cover"] },
  { to: "production", label: "Production", icon: Gauge, stages: ["epub"] },
  { to: "qa", label: "Quality", icon: ShieldCheck, stages: ["qa"] },
  { to: "publish", label: "Publish", icon: Rocket, stages: ["kdp_auth", "kdp_details", "kdp_content", "kdp_pricing", "kdp_submit"] },
  { to: "timeline", label: "Timeline", icon: ScrollText, stages: [] as string[] },
];

export function ProjectLayout() {
  const { pid = "" } = useParams();
  const backend = useBackend();
  const project = useResource<ProjectDetail>(P(pid));
  const workflow = useResource<Workflow>(`${P(pid)}/workflow`);
  const [version, setVersion] = React.useState(0);
  const [lastEvent, setLastEvent] = React.useState<LiveEvent | null>(null);
  const refreshAll = React.useCallback(() => {
    project.refresh();
    workflow.refresh();
    setVersion((v) => v + 1);
  }, [project.refresh, workflow.refresh]); // eslint-disable-line react-hooks/exhaustive-deps
  const debounced = useDebounced(refreshAll, 350);
  const connected = useLiveEvents(pid, (e) => {
    if (e.type === "task.progress") {
      setLastEvent(e);
      return;
    }
    setLastEvent(e);
    debounced();
  });

  if (project.error) {
    return (
      <div className="container py-24 text-center">
        <h2 className="font-serif text-2xl">{backend === "offline" ? "Not connected" : "Project not found"}</h2>
        <p className="mt-2 text-muted-foreground">{project.error}</p>
      </div>
    );
  }
  const ctx: ProjectCtx = { pid, project: project.data, workflow: workflow.data, refresh: refreshAll, version, lastEvent };
  return (
    <div className="container pb-24 pt-6">
      <ProjectHeader project={project.data} workflow={workflow.data} connected={connected} onTimerStopped={() => workflow.refresh()} />
      <StageNav pid={pid} workflow={workflow.data} mode={project.data?.mode} />
      <motion.div key={useLocation().pathname} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}>
        <ErrorBoundary resetKey={useLocation().pathname}><Outlet context={ctx} /></ErrorBoundary>
      </motion.div>
    </div>
  );
}

function ProjectHeader({ project, workflow, connected, onTimerStopped }: { project: ProjectDetail | null; workflow: Workflow | null; connected: boolean; onTimerStopped: () => void }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-4">
      <div className="flex min-w-0 items-center gap-4">
        <div className="flex h-16 w-11 shrink-0 items-center justify-center overflow-hidden rounded-md bg-navy-800 ring-1 ring-white/10">
          {project?.cover_id ? <img src={`${F(project.id)}/covers/${project.cover_id}/image?thumb=1`} className="h-full w-full object-cover" alt="" /> : <BookOpenText className="size-5 text-muted-foreground" />}
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <span className="truncate">{project?.original_filename}</span>
            <span title={connected ? "Live updates connected" : "Reconnecting…"}>{connected ? <Wifi className="size-3 text-emerald-400" /> : <WifiOff className="size-3 text-amber-400" />}</span>
          </div>
          <h1 className="truncate font-serif text-2xl font-semibold">{project?.title ?? "…"}</h1>
          <div className="mt-1 flex items-center gap-2">
            {project && <KdpBadge state={project.kdp_state} label={project.kdp_state_label} />}
            {project?.author && <span className="text-xs text-muted-foreground">by {project.author}</span>}
          </div>
        </div>
      </div>
      {workflow && <WorkflowTimer workflow={workflow} pid={project?.id} onStopped={onTimerStopped} />}
    </div>
  );
}

export function WorkflowTimer({ workflow, compact, pid, onStopped }: { workflow: Workflow; compact?: boolean; pid?: string; onStopped?: () => void }) {
  const [stopping, setStopping] = React.useState(false);
  const stop = async () => {
    if (!pid || !window.confirm("Stop the 120-minute timer for this book? It is recorded as stopped by you, not as a KDP submission. Use this when publishing has to wait, for example for KDP's weekly limit.")) return;
    setStopping(true);
    try {
      await api.post(`${P(pid)}/workflow/stop-timer`);
      onStopped?.();
    } finally {
      setStopping(false);
    }
  };
  const now = useNow(workflow.running);
  const start = new Date(workflow.started_at).getTime();
  const end = workflow.completed_at ? new Date(workflow.completed_at).getTime() : now;
  const elapsed = (end - start) / 1000;
  const target = workflow.target_minutes * 60;
  const remaining = target - elapsed;
  const pct = Math.min(100, (elapsed / target) * 100);
  const over = remaining < 0;
  const stage = workflow.stages.find((s) => s.key === workflow.current_stage);
  return (
    <div className={cn("glass flex items-center gap-4 rounded-2xl px-4 py-3", compact && "px-3 py-2")}>
      <div className="relative size-14">
        <svg viewBox="0 0 36 36" className="size-14 -rotate-90">
          <circle cx="18" cy="18" r="15.5" fill="none" stroke="rgba(59,47,34,0.1)" strokeWidth="3" />
          <circle cx="18" cy="18" r="15.5" fill="none" stroke={over ? "#d97706" : workflow.running ? "#0f8a63" : "#34d399"} strokeWidth="3" strokeLinecap="round" strokeDasharray={`${(pct / 100) * 97.4} 97.4`} />
        </svg>
        <Clock3 className="absolute inset-0 m-auto size-4 text-muted-foreground" />
      </div>
      <div>
        <div className="text-[11px] uppercase tracking-wider text-muted-foreground">{workflow.running ? "Elapsed · 120-min target" : workflow.stopped_reason ? "Timer stopped by you" : "Submitted in"}</div>
        <div className="font-mono text-xl font-semibold tabular-nums">{formatDuration(elapsed)}</div>
        <div className={cn("text-xs", over ? "text-amber-300" : "text-muted-foreground")}>
          {workflow.running ? (over ? `${formatDuration(-remaining)} over target` : `${formatDuration(remaining)} remaining`) : over ? "over target" : "within target"}
          {workflow.running && stage && <> · {stage.label}</>}
        </div>
        {workflow.running && pid && (
          <button onClick={stop} disabled={stopping} className="mt-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
            {stopping ? "Stopping…" : "Stop timer"}
          </button>
        )}
      </div>
    </div>
  );
}

function StageNav({ pid, workflow, mode }: { pid: string; workflow: Workflow | null; mode?: string }) {
  const navigate = useNavigate();
  const loc = useLocation();
  const statusFor = (stages: string[]) => {
    if (!workflow || !stages.length) return "none";
    const st = workflow.stages.filter((s) => stages.includes(s.key));
    if (st.every((s) => s.status === "completed")) return "done";
    if (st.some((s) => s.status === "failed")) return "failed";
    if (st.some((s) => s.key === workflow.current_stage)) return "current";
    return "pending";
  };
  return (
    <div className="mb-8 overflow-x-auto">
      <div className="flex min-w-max gap-1 rounded-full border hairline bg-navy-950/40 p-1.5 backdrop-blur-xl">
        {TABS.filter((t) => !("writeOnly" in t) || mode === "write").map((t) => {
          const active = loc.pathname.endsWith(`/${t.to}`);
          const st = statusFor(t.stages);
          return (
            <button
              key={t.to}
              onClick={() => navigate(`/projects/${pid}/${t.to}`)}
              className={cn(
                "relative flex items-center gap-2 rounded-full px-4 py-2 text-sm transition-colors",
                active ? "text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {active && <motion.span layoutId="tab" className="absolute inset-0 rounded-full bg-gradient-to-b from-white/[0.10] to-white/[0.04] ring-1 ring-emerald-200/15" transition={{ type: "spring", duration: 0.4 }} />}
              <span className="relative flex items-center gap-2">
                {st === "done" ? (
                  <span className="flex size-4 items-center justify-center rounded-full bg-emerald-400 text-navy-950"><Check className="size-3" strokeWidth={3} /></span>
                ) : (
                  <t.icon className={cn("size-4", st === "current" && "text-emerald-300", st === "failed" && "text-red-300")} />
                )}
                {t.label}
                {st === "current" && <span className="size-1.5 rounded-full bg-emerald-400 shadow-[0_0_8px_2px_rgba(52,211,153,0.6)]" />}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
