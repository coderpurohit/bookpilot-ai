import * as React from "react";
import { Link } from "react-router-dom";
import { ArrowRight, BookDown, CheckCircle2, FileArchive, Hammer, ImageDown, Terminal } from "lucide-react";
import { api, F, P, type Build, type Task } from "@/lib/api";
import { useResource, withLiveProgress } from "@/lib/hooks";
import { formatBytes, formatDateTime } from "@/lib/utils";
import { EmptyState, TaskProgress, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Stat } from "@/components/ui/primitives";

export default function Production() {
  const { pid, project, version, lastEvent, refresh } = useProject();
  const res = useResource<{ builds: Build[]; last_task: Task | null }>(`${P(pid)}/builds`);
  const [logFor, setLogFor] = React.useState<string | null>(null);
  const toast = useToast();
  React.useEffect(() => void res.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  const builds = res.data?.builds ?? [];
  const latest = builds[0];
  const task = withLiveProgress(res.data?.last_task ?? null, lastEvent);
  const running = task?.status === "running" || task?.status === "pending";
  const shownLog = builds.find((b) => b.id === (logFor ?? latest?.id));

  const blockers: string[] = [];
  if (project && !project.manuscript_approved_at) blockers.push("Approve the manuscript in the Studio.");
  if (project && !project.cover_id) blockers.push("Generate or upload a cover.");

  const build = async () => {
    try {
      await api.post(`${P(pid)}/epub/build`);
      toast("info", "Building EPUB3 — validation runs automatically afterwards.");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-4">
          <div>
            <CardTitle>EPUB3 production</CardTitle>
            <CardDescription>Packages your approved chapters, metadata and cover into a Kindle-ready EPUB3 with navigation, NCX and landmarks.</CardDescription>
          </div>
          <Button onClick={build} loading={running} disabled={blockers.length > 0}>
            <Hammer /> {latest ? "Rebuild EPUB" : "Generate EPUB"}
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          {blockers.length > 0 && <div className="rounded-lg border border-amber-400/20 bg-amber-400/5 p-3 text-sm text-amber-200">Before building: {blockers.join(" ")}</div>}
          {latest && !project?.build_current && !running && (
            <div className="rounded-lg border border-amber-400/20 bg-amber-400/5 p-3 text-sm text-amber-200">The manuscript, metadata or cover changed after v{latest.version} was built. Rebuild to include the changes.</div>
          )}
          <TaskProgress task={task} pid={pid} onChanged={refresh} />
        </CardContent>
      </Card>

      {!latest && !running ? (
        <EmptyState icon={<FileArchive />} title="No EPUB yet">Build the EPUB once the manuscript is approved and a cover is selected.</EmptyState>
      ) : latest ? (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Latest version" value={`v${latest.version}`} sub={formatDateTime(latest.created_at)} icon={<FileArchive />} />
            <Stat label="File size" value={formatBytes(latest.size_bytes)} sub="KDP limit 650 MB" />
            <Stat label="Chapters" value={latest.chapter_count} />
            <Stat label="Words" value={latest.word_count.toLocaleString()} />
          </div>
          <div className="grid gap-6 lg:grid-cols-[1fr_1fr]">
            <Card>
              <CardHeader><CardTitle className="text-base">Downloads</CardTitle></CardHeader>
              <CardContent className="space-y-3">
                <a href={`${F(pid)}/builds/${latest.id}/download`} className="flex items-center gap-3 rounded-xl border hairline bg-navy-950/40 p-4 hover:bg-white/[0.03]">
                  <BookDown className="size-6 text-emerald-300" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{latest.filename}</div>
                    <div className="text-xs text-muted-foreground">EPUB3 · {formatBytes(latest.size_bytes)} · sha256 {latest.sha256.slice(0, 12)}…</div>
                  </div>
                </a>
                {latest.cover_id && (
                  <a href={`${F(pid)}/builds/${latest.id}/cover`} className="flex items-center gap-3 rounded-xl border hairline bg-navy-950/40 p-4 hover:bg-white/[0.03]">
                    <ImageDown className="size-6 text-emerald-300" />
                    <div>
                      <div className="font-medium">cover.jpg</div>
                      <div className="text-xs text-muted-foreground">Upload this as the KDP eBook cover</div>
                    </div>
                  </a>
                )}
                <Button asChild variant="secondary" className="w-full">
                  <Link to={`/projects/${pid}/qa`}>Open Quality Assurance <ArrowRight /></Link>
                </Button>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="flex-row items-center justify-between">
                <CardTitle className="flex items-center gap-2 text-base"><Terminal className="size-4" /> Production log · v{shownLog?.version}</CardTitle>
              </CardHeader>
              <CardContent>
                <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-lg bg-black/40 p-3 font-mono text-[11px] leading-relaxed text-emerald-100/80">{shownLog?.log.join("\n")}</pre>
              </CardContent>
            </Card>
          </div>
          <Card>
            <CardHeader><CardTitle className="text-base">Version history</CardTitle></CardHeader>
            <CardContent className="divide-y divide-white/[0.05]">
              {builds.map((b) => (
                <div key={b.id} className="flex flex-wrap items-center gap-3 py-2.5 text-sm">
                  <span className="w-10 font-mono">v{b.version}</span>
                  <span className="text-muted-foreground">{formatDateTime(b.created_at)}</span>
                  <span className="text-muted-foreground">{formatBytes(b.size_bytes)} · {b.chapter_count} chapters</span>
                  {b.is_current ? <Badge><CheckCircle2 className="size-3" /> matches current content</Badge> : <Badge variant="secondary">outdated</Badge>}
                  <div className="ml-auto flex gap-1">
                    <Button size="sm" variant="ghost" onClick={() => setLogFor(b.id)}>Log</Button>
                    <Button size="sm" variant="ghost" asChild><a href={`${F(pid)}/builds/${b.id}/download`}>Download</a></Button>
                  </div>
                </div>
              ))}
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}
