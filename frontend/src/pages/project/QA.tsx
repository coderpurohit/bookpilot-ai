import * as React from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, BookOpen, CheckCircle2, ChevronLeft, ChevronRight, RefreshCw, ShieldAlert, ShieldCheck, XCircle } from "lucide-react";
import { api, F, P, type Build, type Issue, type Task, type Validation } from "@/lib/api";
import { useResource, withLiveProgress } from "@/lib/hooks";
import { cn, formatDateTime } from "@/lib/utils";
import { EmptyState, IssueRow, TaskProgress, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Select, Stat } from "@/components/ui/primitives";

interface QaData {
  build: Build | null;
  build_current: boolean;
  validation: Validation | null;
  ready: boolean;
  reasons: string[];
  last_task: Task | null;
}

export default function QA() {
  const { pid, version, lastEvent, refresh } = useProject();
  const res = useResource<QaData>(`${P(pid)}/qa`);
  const [filter, setFilter] = React.useState<"all" | "error" | "warning" | "info">("all");
  const navigate = useNavigate();
  const toast = useToast();
  React.useEffect(() => void res.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  const d = res.data;
  const v = d?.validation;
  const task = withLiveProgress(d?.last_task ?? null, lastEvent);
  const running = task?.status === "running" || task?.status === "pending";

  const revalidate = async () => {
    try {
      await api.post(`${P(pid)}/qa/validate`);
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };
  const rebuild = async () => {
    try {
      await api.post(`${P(pid)}/epub/build`);
      toast("info", "Rebuilding — validation follows automatically.");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const fixAction = (i: Issue) => {
    if (!i.fix) return null;
    const go = (to: string, label: string) => <Button size="sm" variant="ghost" onClick={() => navigate(`/projects/${pid}/${to}`)}>{label} <ArrowRight /></Button>;
    switch (i.fix.action) {
      case "edit_chapter":
      case "edit_chapter_by_page":
        return go("studio", "Fix in Studio");
      case "edit_metadata":
        return go("design", "Edit metadata");
      case "cover":
        return go("design", "Fix cover");
      case "rebuild":
        return <Button size="sm" variant="ghost" onClick={rebuild}>Rebuild</Button>;
      default:
        return null;
    }
  };

  if (!res.loading && !d?.build) {
    return <EmptyState icon={<ShieldCheck />} title="Nothing to check yet" action={<Button onClick={() => navigate(`/projects/${pid}/production`)}>Go to production</Button>}>Build the EPUB first. Validation runs automatically after every build.</EmptyState>;
  }
  const issues = (v?.issues ?? []).filter((i) => filter === "all" || i.severity === filter);
  const infoCount = v?.issues.filter((i) => i.severity === "info").length ?? 0;
  const kp = (v?.stats as { kindle_previewer?: { available: boolean; ran?: boolean } } | undefined)?.kindle_previewer;

  return (
    <div className="space-y-6">
      <div className={cn("glass flex flex-wrap items-center gap-4 rounded-2xl p-5", d?.ready ? "ring-1 ring-emerald-400/30" : "ring-1 ring-amber-400/20")}>
        {d?.ready ? <ShieldCheck className="size-10 text-emerald-300" /> : <ShieldAlert className="size-10 text-amber-300" />}
        <div className="min-w-0 flex-1">
          <div className="font-serif text-xl font-semibold">{d?.ready ? "Ready for KDP" : "Not ready for publishing yet"}</div>
          <div className="text-sm text-muted-foreground">
            {d?.ready ? `EPUB v${d.build?.version} passed EPUBCheck ${v?.epubcheck_version ?? ""} and BookPilot's content checks.` : d?.reasons.join(" ")}
          </div>
        </div>
        <div className="flex gap-2">
          {!d?.build_current && <Button variant="secondary" onClick={rebuild}><RefreshCw /> Rebuild</Button>}
          <Button variant="outline" onClick={revalidate} loading={running}><RefreshCw /> Revalidate</Button>
          {d?.ready && <Button onClick={() => navigate(`/projects/${pid}/publish`)}>Publish to KDP <ArrowRight /></Button>}
        </div>
      </div>
      <TaskProgress task={task?.status === "completed" ? null : task} pid={pid} onChanged={refresh} />

      {v && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Errors" value={v.error_count} icon={<XCircle />} />
          <Stat label="Warnings" value={v.warning_count} />
          <Stat label="EPUBCheck" value={v.epubcheck_available ? "Ran" : "Missing"} sub={v.epubcheck_version ?? "install Java + EPUBCheck"} icon={v.epubcheck_available ? <CheckCircle2 /> : <ShieldAlert />} />
          <Stat label="Checked" value={formatDateTime(v.created_at)} sub={kp?.available ? (kp.ran === false ? "Kindle Previewer failed to run" : "Kindle Previewer conversion checked") : "Kindle Previewer not installed (optional)"} />
        </div>
      )}

      <div className="grid gap-6 xl:grid-cols-[1fr_1fr]">
        <Card>
          <CardHeader className="flex-row items-center justify-between">
            <div>
              <CardTitle className="text-base">Errors & warnings</CardTitle>
              <CardDescription>From EPUBCheck and BookPilot's integrity checks.</CardDescription>
            </div>
            <Select value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} className="w-36">
              <option value="all">All ({v?.issues.length ?? 0})</option>
              <option value="error">Errors ({v?.error_count ?? 0})</option>
              <option value="warning">Warnings ({v?.warning_count ?? 0})</option>
              <option value="info">Info ({infoCount})</option>
            </Select>
          </CardHeader>
          <CardContent className="max-h-[70vh] space-y-2 overflow-y-auto">
            {v && issues.length === 0 && <div className="flex items-center gap-2 text-sm text-emerald-300"><CheckCircle2 className="size-4" /> Nothing to show.</div>}
            {issues.map((i, k) => <IssueRow key={k} issue={i} action={fixAction(i)} />)}
          </CardContent>
        </Card>
        {d?.build && <EpubPreview pid={pid} build={d.build} />}
      </div>
    </div>
  );
}

function EpubPreview({ pid, build }: { pid: string; build: Build }) {
  const spine = useResource<{ items: { path: string; title: string }[] }>(`${P(pid)}/builds/${build.id}/spine`);
  const [i, setI] = React.useState(0);
  const items = spine.data?.items ?? [];
  const item = items[i];
  return (
    <Card className="flex flex-col">
      <CardHeader className="flex-row items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base"><BookOpen className="size-4" /> Preview · v{build.version}</CardTitle>
        <div className="flex items-center gap-1">
          <Button size="icon" variant="ghost" disabled={i <= 0} onClick={() => setI(i - 1)}><ChevronLeft /></Button>
          <Select value={String(i)} onChange={(e) => setI(Number(e.target.value))} className="w-48">
            {items.map((it, k) => <option key={it.path} value={k}>{it.title}</option>)}
          </Select>
          <Button size="icon" variant="ghost" disabled={i >= items.length - 1} onClick={() => setI(i + 1)}><ChevronRight /></Button>
        </div>
      </CardHeader>
      <CardContent className="flex-1">
        <div className="mx-auto aspect-[3/4] max-h-[70vh] overflow-hidden rounded-xl bg-[#fbf8f1] shadow-2xl ring-1 ring-white/10">
          {item && <iframe title="EPUB page" sandbox="allow-same-origin" src={`${F(pid)}/builds/${build.id}/file/${item.path}`} className="h-full w-full" />}
        </div>
        <p className="mt-2 text-center text-xs text-muted-foreground">Rendered from the built EPUB file. Kindle devices apply their own fonts and margins — check KDP's previewer during publishing too.</p>
      </CardContent>
    </Card>
  );
}
