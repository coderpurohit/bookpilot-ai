import * as React from "react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { ChevronLeft, ChevronRight, Loader2 } from "lucide-react";
import { Button } from "./ui/button";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

/** Renders one page of a PDF (File or URL) with PDF.js, with page navigation. */
export function PdfPreview({ source, page: controlledPage, onPageChange, highlightPages }: { source: File | string; page?: number; onPageChange?: (p: number) => void; highlightPages?: Record<number, string> }) {
  const canvas = React.useRef<HTMLCanvasElement>(null);
  const [doc, setDoc] = React.useState<pdfjs.PDFDocumentProxy | null>(null);
  const [internalPage, setInternalPage] = React.useState(1);
  const [error, setError] = React.useState<string | null>(null);
  const [rendering, setRendering] = React.useState(false);
  const page = controlledPage ?? internalPage;
  const setPage = (p: number) => (onPageChange ? onPageChange(p) : setInternalPage(p));

  React.useEffect(() => {
    let cancelled = false;
    let loaded: pdfjs.PDFDocumentProxy | null = null;
    (async () => {
      try {
        const data = typeof source === "string" ? { url: source } : { data: new Uint8Array(await source.arrayBuffer()) };
        loaded = await pdfjs.getDocument(data).promise;
        if (!cancelled) {
          setDoc(loaded);
          setError(null);
        }
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    })();
    return () => {
      cancelled = true;
      loaded?.destroy();
    };
  }, [source]);

  React.useEffect(() => {
    if (!doc || !canvas.current) return;
    let task: pdfjs.RenderTask | null = null;
    (async () => {
      setRendering(true);
      const p = await doc.getPage(Math.min(Math.max(1, page), doc.numPages));
      const viewport = p.getViewport({ scale: 1.4 });
      const c = canvas.current!;
      c.width = viewport.width;
      c.height = viewport.height;
      task = p.render({ canvasContext: c.getContext("2d")!, viewport });
      try {
        await task.promise;
      } catch {
        /* cancelled */
      }
      setRendering(false);
    })();
    return () => task?.cancel();
  }, [doc, page]);

  if (error) return <div className="rounded-xl border border-red-400/30 bg-red-500/10 p-4 text-sm text-red-200">PDF preview failed: {error}</div>;
  const n = doc?.numPages ?? 0;
  const tag = highlightPages?.[page];
  return (
    <div className="flex flex-col gap-3">
      <div className="relative overflow-hidden rounded-xl bg-white/95 shadow-2xl ring-1 ring-white/10">
        <canvas ref={canvas} className="block h-auto w-full" />
        {(!doc || rendering) && <div className="absolute inset-0 flex items-center justify-center bg-navy-950/20"><Loader2 className="size-6 animate-spin text-navy-700" /></div>}
        {tag && <span className="absolute left-3 top-3 rounded-full bg-navy-950/85 px-2.5 py-1 text-xs text-amber-200">{tag}</span>}
      </div>
      <div className="flex items-center justify-between">
        <Button size="icon" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft /></Button>
        <span className="font-mono text-xs text-muted-foreground">page {page} / {n || "…"}</span>
        <Button size="icon" variant="ghost" disabled={page >= n} onClick={() => setPage(page + 1)}><ChevronRight /></Button>
      </div>
    </div>
  );
}
