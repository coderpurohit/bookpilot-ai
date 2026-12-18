import * as React from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, FileText, Image, Languages, RefreshCw, ScanText, Table2, Type } from "lucide-react";
import { api, F, P, type Analysis as AnalysisT, type Health, type Task } from "@/lib/api";
import { useResource, withLiveProgress } from "@/lib/hooks";
import { formatBytes } from "@/lib/utils";
import { EmptyState, IssueRow, TaskProgress, errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { PdfPreview } from "@/components/PdfPreview";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Stat } from "@/components/ui/primitives";

export default function Analysis() {
  const { pid, project, version, lastEvent, refresh } = useProject();
  const res = useResource<{ analysis: AnalysisT | null; task: Task | null; page_count: number | null }>(`${P(pid)}/analysis`);
  const [page, setPage] = React.useState(1);
  const toast = useToast();
  React.useEffect(() => void res.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  // Merge live progress events into the displayed task (real counts from the worker).
  const task = withLiveProgress(res.data?.task ?? null, lastEvent);
  const a = res.data?.analysis;
  // Tesseract was missing when this PDF was analysed but is installed now:
  // the saved report does not change by itself, so offer the re-run up front.
  const health = useResource<Health>("/api/health");
  const ocrNowAvailable =
    !!a && !a.tesseract.available && !!health.data?.tesseract.available && a.missing_content_pages.length > 0;

  const rerun = async () => {
    try {
      await api.post(`${P(pid)}/analyze`);
      toast("info", "Re-running extraction (existing chapters are kept).");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    }
  };

  const tags: Record<number, string> = {};
  a?.ocr_pages.forEach((p) => (tags[p] = "Scanned · OCR"));
  a?.missing_content_pages.forEach((m) => (tags[m.page] = `Unreadable: ${m.reason}`));
  a?.empty_pages.forEach((p) => (tags[p] = "Blank page"));

  return (
    <div className="grid gap-6 lg:grid-cols-[1fr_400px]">
      <div className="space-y-6">
        <TaskProgress task={task} pid={pid} onChanged={refresh} />
        {ocrNowAvailable && task?.status !== "running" && task?.status !== "pending" && (
          <Card className="border-emerald-400/40 bg-emerald-400/10">
            <CardContent className="flex flex-wrap items-center justify-between gap-4 py-4">
              <div className="text-sm">
                <div className="font-medium text-emerald-200">Tesseract OCR is now installed ({health.data?.tesseract.version})</div>
                <div className="text-muted-foreground">
                  This report was made before it was available. Re-run extraction to recover {a!.missing_content_pages.length} unreadable page(s), then re-detect chapters in the Manuscript tab.
                </div>
              </div>
              <Button onClick={rerun}><RefreshCw /> Re-run extraction & OCR</Button>
            </CardContent>
          </Card>
        )}
        {!a && task?.status !== "running" && task?.status !== "pending" && (
          <EmptyState icon={<ScanText />} title="Not analysed yet" action={<Button onClick={rerun}>Run analysis</Button>}>
            Extraction has not completed for this PDF.
          </EmptyState>
        )}
        {a && (
          <>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Pages" value={a.page_count} sub={project ? formatBytes(project.pdf_size_bytes) : undefined} icon={<FileText />} />
              <Stat label="Words extracted" value={a.word_count.toLocaleString()} sub={`${a.text_pages} text pages`} icon={<Type />} />
              <Stat label="Scanned / OCR" value={a.ocr_pages.length} sub={a.ocr_mean_confidence != null ? `${a.ocr_mean_confidence}% mean confidence` : a.scanned_pages ? "OCR unavailable" : "no OCR needed"} icon={<ScanText />} />
              <Stat label="Images · tables" value={`${a.image_count} · ${a.table_count}`} sub={a.decorative_images_removed ? `${a.decorative_images_removed} decorative removed` : undefined} icon={<Image />} />
            </div>

            <Card>
              <CardHeader>
                <CardTitle>Analysis report</CardTitle>
                <CardDescription>What was found in the PDF and what needs your attention.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                {a.missing_content_pages.map((m) => (
                  <IssueRow key={m.page} issue={{ severity: "error", message: `Page ${m.page}: ${m.reason.replace(/\.\s*$/, "")}. Restore this text manually in the Manuscript Studio or confirm it can be omitted.` }} action={<Button size="sm" variant="ghost" onClick={() => setPage(m.page)}>View</Button>} />
                ))}
                {a.low_confidence_pages.map((l) => (
                  <IssueRow key={`l${l.page}`} issue={{ severity: "warning", message: `Page ${l.page} was OCR'd with low confidence (${l.confidence}%). Proofread it carefully.` }} action={<Button size="sm" variant="ghost" onClick={() => setPage(l.page)}>View</Button>} />
                ))}
                {!a.tesseract.available && a.scanned_pages > 0 && (
                  <IssueRow issue={{ severity: "error", message: `Tesseract OCR is not installed, so ${a.scanned_pages} scanned page(s) have no text. Install Tesseract (see SETUP_GUIDE.md) and re-run the analysis.` }} />
                )}
                {a.empty_pages.length > 0 && <IssueRow issue={{ severity: "info", message: `Blank pages skipped: ${a.empty_pages.join(", ")}` }} />}
                {a.running_heads_removed.length > 0 && <IssueRow issue={{ severity: "info", message: `Removed running headers/footers and page numbers: ${a.running_heads_removed.slice(0, 4).map((h) => `“${h}”`).join(", ")}${a.running_heads_removed.length > 4 ? "…" : ""}` }} />}
                {a.pdf_repaired && <IssueRow issue={{ severity: "warning", message: "The PDF had structural errors and was repaired while reading. Check the extracted text." }} />}
                <div className="grid gap-3 pt-3 text-sm sm:grid-cols-2">
                  <Fact icon={<Languages />} label="Detected language" value={`${a.language.toUpperCase()} (${Math.round(a.language_confidence * 100)}% of sampled words)`} />
                  <Fact icon={<Type />} label="Body font size" value={`${a.body_font_size} pt`} />
                  <Fact icon={<FileText />} label="PDF bookmarks (outline)" value={a.outline_entries ? `${a.outline_entries} entries — used for chapters` : "none — typography used"} />
                  <Fact icon={<Table2 />} label="Document type" value={a.is_scanned_document ? "Mostly scanned" : "Text-based"} />
                </div>
              </CardContent>
            </Card>

            {project?.structure_info && (
              <Card>
                <CardHeader>
                  <CardTitle>Chapter structure</CardTitle>
                  <CardDescription>
                    Detected using <b className="text-foreground">{project.structure_info.method.replace(/_/g, " ")}</b>
                    {project.structure_info.ai.used ? ` with local AI review (${project.structure_info.ai.model})` : project.structure_info.ai.error ? ` · local AI not used: ${project.structure_info.ai.error}` : ""}.
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex flex-wrap items-center justify-between gap-4">
                  <div className="flex gap-6 text-sm">
                    <div><div className="font-serif text-2xl">{project.structure_info.chapters}</div><div className="text-xs text-muted-foreground">chapters</div></div>
                    <div><div className="font-serif text-2xl">{project.structure_info.sections}</div><div className="text-xs text-muted-foreground">sub-sections</div></div>
                    <div><div className="font-serif text-2xl">{Object.values(project.structure_info.fixes).filter(Boolean).length}</div><div className="text-xs text-muted-foreground">kinds of formatting fixes</div></div>
                  </div>
                  <Button asChild>
                    <Link to={`/projects/${pid}/studio`}>Review manuscript <ArrowRight /></Link>
                  </Button>
                </CardContent>
              </Card>
            )}
            <div className="flex justify-end">
              <Button variant="ghost" size="sm" onClick={rerun}><RefreshCw /> Re-run extraction & OCR</Button>
            </div>
          </>
        )}
      </div>
      <div className="space-y-3">
        <PdfPreview source={`${F(pid)}/pdf`} page={page} onPageChange={setPage} highlightPages={tags} />
        {a && a.ocr_pages.length > 0 && (
          <div className="flex flex-wrap gap-1.5 text-xs">
            <span className="text-muted-foreground"><AlertTriangle className="mr-1 inline size-3" />OCR pages:</span>
            {a.ocr_pages.map((p) => (
              <button key={p} onClick={() => setPage(p)} className="rounded bg-white/5 px-1.5 font-mono hover:bg-white/10">{p}</button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function Fact({ icon, label, value }: { icon: React.ReactNode; label: string; value: string }) {
  return (
    <div className="flex items-start gap-2.5 rounded-lg bg-white/[0.02] p-3 [&_svg]:size-4 [&_svg]:text-emerald-300">
      <span className="mt-0.5">{icon}</span>
      <div>
        <div className="text-xs text-muted-foreground">{label}</div>
        <div>{value}</div>
      </div>
    </div>
  );
}
