import * as React from "react";
import { IS_LOCAL } from "@/lib/backend";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, BadgeCheck, Camera, Download, ScanSearch, CheckCircle2, CircleDashed, ExternalLink, Eye, Globe2, Hand, KeyRound, Loader2, LogIn, MonitorX, Play, RefreshCw, Rocket, ShieldAlert, ShieldCheck, XCircle } from "lucide-react";
import { api, F, P, type ComplianceCheck, type KdpState, type ManualAction } from "@/lib/api";
import { useResource } from "@/lib/hooks";
import { cn, formatDateTime, relativeTime } from "@/lib/utils";
import { errorText, useToast } from "@/components/common";
import { useProject } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Checkbox, Choice, Dialog, Field, Input, Select, Textarea } from "@/components/ui/primitives";

/** Every state the Publishing Centre distinguishes, in workflow order. */
const FLOW: { key: string; label: string }[] = [
  { key: "not_connected", label: "Not connected" },
  { key: "awaiting_auth", label: "Awaiting KDP sign-in" },
  { key: "authenticated", label: "Authenticated" },
  { key: "ready_for_upload", label: "Ready for upload" },
  { key: "uploading", label: "Uploading" },
  { key: "awaiting_preview", label: "Awaiting preview" },
  { key: "awaiting_final_approval", label: "Awaiting final approval" },
  { key: "submitted", label: "Submitted" },
  { key: "under_review", label: "Under review" },
  { key: "published", label: "Published" },
];
const SUBMITTED = new Set(["submitted", "under_review", "published", "rejected"]);
const STAGE_TAB: Record<string, string> = { manuscript_review: "studio", metadata: "design", cover: "design", epub: "production", qa: "qa" };

export default function Publish() {
  const { pid, version, refresh } = useProject();
  const res = useResource<KdpState>(`${P(pid)}/kdp`);
  const [finalOpen, setFinalOpen] = React.useState(false);
  const [busy, setBusy] = React.useState<string | null>(null);
  const toast = useToast();
  React.useEffect(() => void res.refresh(), [version]); // eslint-disable-line react-hooks/exhaustive-deps
  // While the browser is driving KDP, poll as a fallback to live events.
  React.useEffect(() => {
    if (!res.data?.browser.browser_open) return;
    const id = window.setInterval(res.refresh, 4000);
    return () => window.clearInterval(id);
  }, [res.data?.browser.browser_open, res.refresh]);

  const k = res.data;
  if (!k) return <div className="h-96 animate-pulse rounded-2xl bg-white/[0.02]" />;

  const switchAccount = async () => {
    if (!window.confirm("Sign out of this Amazon account and sign in with another one? Your book and saved progress stay as they are.")) return;
    setBusy("switch");
    try {
      await api.post("/api/kdp/forget-session?confirm=true");
      await new Promise((r) => setTimeout(r, 1500));
      const d = await api.post<KdpState>(`${P(pid)}/kdp/connect`);
      res.setData(d);
      toast("info", "Signed out. A fresh window is opening — sign in with the other account.");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(null);
    }
  };
  const call = async (name: string, url: string, body?: unknown, ok?: string) => {
    setBusy(name);
    try {
      const d = await api.post<KdpState>(url, body);
      res.setData(d);
      if (ok) toast("info", ok);
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(null);
    }
  };

  const approveAndContinue = async (confirmation: string) => {
    setBusy("approve");
    try {
      await api.put<KdpState>(`${P(pid)}/kdp/options`, { confirmations: { [confirmation]: true } });
      res.setData(await api.post<KdpState>(`${P(pid)}/kdp/manual-done`, { action_type: k.manual_action?.type }));
      toast("info", "Approved — BookPilot is ticking it and continuing");
      refresh();
    } catch (e) {
      toast("error", errorText(e));
    } finally {
      setBusy(null);
    }
  };

  const submitted = SUBMITTED.has(k.state);
  const checks = k.compliance.checks;
  const blocking = checks.filter((c) => c.blocking && c.status === "fail");
  const prepBlocking = blocking.filter((c) => !c.id.startsWith("kdp_"));
  const browserOpen = !!k.browser.browser_open;
  const busyText = k.browser.busy;

  return (
    <div className="space-y-6">
      <StateRail k={k} />

      <div className="grid gap-6 xl:grid-cols-[1fr_420px]">
        <div className="space-y-6">
          {/* ---------------- primary action area */}
          <Card className={cn(k.manual_action && "ring-1 ring-amber-400/40")}>
            <CardContent className="space-y-4 pt-6">
              {k.state === "failed" && k.last_error && (
                <div className="flex items-start gap-2 rounded-lg border border-red-400/30 bg-red-500/10 p-3 text-sm text-red-200"><XCircle className="mt-0.5 size-4 shrink-0" /> {k.last_error}</div>
              )}
              {busyText && (
                <div className="flex items-center gap-2 text-sm text-sky-200"><Loader2 className="size-4 animate-spin" /> {busyText}</div>
              )}
              {k.manual_action ? (
                <ManualPanel pid={pid} action={k.manual_action} busy={busy} onDone={(choice) => call("manual", `${P(pid)}/kdp/manual-done`, { action_type: k.manual_action!.type, choice }, "Continuing…")} onApprovePreview={() => call("preview", `${P(pid)}/kdp/approve-preview`, undefined, "Preview approved — moving to rights & pricing")} onRetry={() => call("retry", `${P(pid)}/kdp/retry`, undefined, "Retrying this step")} onCheck={() => call("check", `${P(pid)}/kdp/check-status`, undefined, "Reading your KDP Bookshelf…")} onApprove={(conf) => approveAndContinue(conf)} />
              ) : (
                <PrimaryAction
                  k={k}
                  busy={busy}
                  prepBlocking={prepBlocking}
                  onConnect={() => call("connect", `${P(pid)}/kdp/connect`, undefined, "A Chromium window is opening — sign in to KDP there.")}
                  onSwitch={switchAccount}
                  onStart={() => call("start", `${P(pid)}/kdp/start`, undefined, "Automation started")}
                  onFinal={() => setFinalOpen(true)}
                  onCheck={() => call("check", `${P(pid)}/kdp/check-status`, undefined, "Checking your KDP Bookshelf…")}
                />
              )}
              {!k.submitted_at && !k.manual_action && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  Submitted this book yourself in the KDP window?
                  <Button size="sm" variant="ghost" loading={busy === "check"} onClick={() => call("check", `${P(pid)}/kdp/check-status`, undefined, "Reading your KDP Bookshelf…")}>
                    <RefreshCw /> Check my KDP Bookshelf
                  </Button>
                </div>
              )}
              {browserOpen && (
                <div className="flex flex-wrap items-center gap-2 border-t hairline pt-3 text-xs text-muted-foreground">
                  <span className="flex items-center gap-1.5"><span className="size-1.5 rounded-full bg-emerald-400" /> KDP browser window open</span>
                  {k.browser.current_url && <span className="max-w-[340px] truncate font-mono">{k.browser.current_url}</span>}
                  <Button size="sm" variant="ghost" className="ml-auto" onClick={() => call("close", `${P(pid)}/kdp/close`)}><MonitorX /> Close browser</Button>
                </div>
              )}
            </CardContent>
          </Card>

          <StepsCard k={k} />
          {!submitted && <OptionsCard pid={pid} k={k} onChange={(d) => res.setData(d)} />}
          <EvidenceCard pid={pid} k={k} />
        </div>

        <div className="space-y-6">
          {!submitted && <ChecklistCard pid={pid} checks={checks} k={k} />}
          {!submitted && <AccountGuide />}
          {submitted && (
            <Card>
              <CardHeader><CardTitle className="text-base">What happens now</CardTitle></CardHeader>
              <CardContent className="space-y-2 text-sm text-muted-foreground">
                <p>• Amazon reviews the book; this commonly takes up to 72 hours. BookPilot cannot speed this up or guarantee approval.</p>
                <p>• Use “Check status” to read your KDP Bookshelf again. The book is only marked Published when KDP shows it as Live.</p>
                <p>• Resubmitting is blocked here to prevent duplicates. Make later changes directly in KDP.</p>
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      <FinalApproval open={finalOpen} onClose={() => setFinalOpen(false)} k={k} onSubmit={async (text, acks) => {
        setBusy("publish");
        try {
          const d = await api.post<KdpState>(`${P(pid)}/kdp/publish`, { confirm_text: text, acknowledgements: acks });
          res.setData(d);
          setFinalOpen(false);
          toast("info", "Approved. BookPilot is clicking Publish in KDP and will record Amazon's confirmation.");
          refresh();
        } catch (e) {
          toast("error", errorText(e));
        } finally {
          setBusy(null);
        }
      }} busy={busy === "publish"} />
    </div>
  );
}

/* ------------------------------------------------------------------ state rail */
function StateRail({ k }: { k: KdpState }) {
  const idx = FLOW.findIndex((f) => f.key === k.state);
  const bad = k.state === "rejected" || k.state === "failed";
  return (
    <div className="glass overflow-x-auto rounded-2xl p-4">
      <div className="flex min-w-max items-center gap-1">
        {FLOW.map((f, i) => {
          const done = idx >= 0 && i < idx;
          const cur = i === idx;
          return (
            <React.Fragment key={f.key}>
              <div className={cn("flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs", cur ? "bg-emerald-400/15 text-emerald-200 ring-1 ring-emerald-400/40" : done ? "text-emerald-300/80" : "text-muted-foreground/60")}>
                {done ? <CheckCircle2 className="size-3.5" /> : cur ? <span className="size-2 rounded-full bg-emerald-400 shadow-[0_0_8px_2px_rgba(52,211,153,0.6)]" /> : <CircleDashed className="size-3.5" />}
                {f.label}
              </div>
              {i < FLOW.length - 1 && <span className={cn("h-px w-4", done ? "bg-emerald-400/50" : "bg-white/10")} />}
            </React.Fragment>
          );
        })}
        {bad && (
          <div className="ml-2 flex items-center gap-1.5 rounded-full bg-red-500/15 px-2.5 py-1 text-xs text-red-200 ring-1 ring-red-400/40">
            <XCircle className="size-3.5" /> {k.state_label}
          </div>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ primary action */
function PrimaryAction({ k, busy, prepBlocking, onConnect, onStart, onFinal, onCheck, onSwitch }: { k: KdpState; busy: string | null; prepBlocking: ComplianceCheck[]; onConnect: () => void; onStart: () => void; onFinal: () => void; onCheck: () => void; onSwitch: () => void }) {
  const s = k.state;
  if (SUBMITTED.has(s)) {
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-3">
          {s === "published" ? <BadgeCheck className="size-10 text-emerald-300" /> : s === "rejected" ? <ShieldAlert className="size-10 text-red-300" /> : <Rocket className="size-10 text-emerald-300" />}
          <div>
            <div className="font-serif text-2xl font-semibold">{k.state_label}</div>
            <div className="text-sm text-muted-foreground">
              {k.submitted_at && <>Submitted {formatDateTime(k.submitted_at)}. </>}
              {k.kdp_status_text && <>KDP Bookshelf says: “{k.kdp_status_text}”. </>}
              {k.last_status_check_at && <>Last checked {relativeTime(k.last_status_check_at)}.</>}
            </div>
          </div>
        </div>
        {k.asin && <div className="text-sm">ASIN: <span className="font-mono">{k.asin}</span> · <a className="text-emerald-300 hover:underline" href={`https://www.amazon.com/dp/${k.asin}`} target="_blank" rel="noreferrer">View on Amazon <ExternalLink className="inline size-3" /></a></div>}
        <p className="text-sm text-muted-foreground">
          {s === "published" ? "Your Bookshelf shows the book as LIVE." : s === "rejected" ? "KDP flagged an issue. Open your Bookshelf in KDP to read Amazon's message, fix it there, and resubmit." : "Amazon reviews new books, usually within 72 hours. BookPilot does not mark the book as published until your KDP Bookshelf says it is live."}
        </p>
        <Button onClick={onCheck} loading={busy === "check"} variant="secondary"><RefreshCw /> Check status on KDP Bookshelf</Button>
      </div>
    );
  }
  if (s === "awaiting_final_approval") {
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-3"><Hand className="size-8 text-amber-300" /><div className="font-serif text-xl font-semibold">Everything is saved in KDP as a draft — waiting for you</div></div>
        <p className="text-sm text-muted-foreground">Details, files and pricing are saved in your KDP draft. Nothing has been published. Review the KDP window one last time, then give your final approval. BookPilot clicks “Publish Your Kindle eBook” only after this.</p>
        <Button size="lg" onClick={onFinal} className="w-full"><Rocket /> Review & approve final submission</Button>
      </div>
    );
  }
  if (s === "not_connected" || s === "failed") {
    return (
      <div className="space-y-3">
        <div className="flex items-center gap-3"><KeyRound className="size-8 text-emerald-300" /><div className="font-serif text-xl font-semibold">Publish to Amazon KDP</div></div>
        <p className="text-sm text-muted-foreground">Opens a real Chromium window {IS_LOCAL ? "on this computer" : "on the PC that runs BookPilot (not on your device)"} at kdp.amazon.com. {IS_LOCAL ? "You sign in yourself" : "The person at that PC signs in"}, including any one-time code, CAPTCHA or identity check. BookPilot never sees or stores your password. Each connection starts signed out, so you can use any Amazon account.</p>
        <Button size="lg" onClick={onConnect} loading={busy === "connect"} className="w-full"><LogIn /> {s === "failed" ? "Reconnect to KDP" : "Connect my KDP account"}</Button>
      </div>
    );
  }
  if (s === "awaiting_auth") {
    return (
      <div className="flex items-start gap-3">
        <Loader2 className="mt-1 size-5 animate-spin text-amber-300" />
        <div>
          <div className="font-serif text-xl font-semibold">{IS_LOCAL ? "Sign in to KDP in the browser window" : "Waiting for the KDP sign-in on the BookPilot PC"}</div>
          <p className="mt-1 text-sm text-muted-foreground">Complete Amazon's sign-in, including OTP, CAPTCHA or identity checks. BookPilot detects the Bookshelf automatically and continues. The 120-minute timer keeps running.</p>
          <Button size="sm" variant="ghost" className="mt-2" onClick={onConnect} loading={busy === "connect"}>Window closed? Reopen it</Button>
        </div>
      </div>
    );
  }
  // authenticated / ready_for_upload / uploading / awaiting_preview (without manual action)
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3"><ShieldCheck className="size-8 text-emerald-300" /><div className="font-serif text-xl font-semibold">{k.state === "uploading" ? "Working in KDP…" : "Signed in — ready to fill in KDP"}</div></div>
      {prepBlocking.length > 0 ? (
        <div className="text-sm text-amber-200">
          <p>Resolve {prepBlocking.length} item(s) before automation can start:</p>
          <ul className="mt-1 list-disc pl-5">
            {prepBlocking.map((c) => <li key={c.id}><span className="font-medium">{c.label}</span>: {c.message}</li>)}
          </ul>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">BookPilot will fill in the details page, upload your EPUB and cover, then fill in rights and pricing, saving each page as a draft. It stops for your review at each checkpoint and never clicks Publish without your approval.</p>
      )}
      <Button size="lg" className="w-full" onClick={onStart} loading={busy === "start" || k.state === "uploading"} disabled={prepBlocking.length > 0}><Play /> {Object.keys(k.steps).length > 1 ? "Continue automation" : "Start KDP automation"}</Button>
      {k.state !== "uploading" && (
        <Button size="sm" variant="ghost" onClick={onSwitch} loading={busy === "switch"}><LogIn /> Use a different Amazon account</Button>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ manual handoff */
function ManualPanel({ pid, action, busy, onDone, onApprovePreview, onRetry, onCheck, onApprove }: { pid: string; action: ManualAction; busy: string | null; onDone: (choice?: "adopt" | "create_new" | "dismiss") => void; onApprovePreview: () => void; onRetry: () => void; onCheck: () => void; onApprove: (confirmation: string) => void }) {
  const isPreview = action.type === "preview";
  const isDup = action.type === "duplicate_found";
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-amber-400/15 text-amber-300">{isPreview ? <Eye className="size-5" /> : <Hand className="size-5" />}</span>
        <div>
          <div className="text-xs font-medium uppercase tracking-wider text-amber-300">Your action needed in the KDP window</div>
          <div className="font-serif text-xl font-semibold">{action.title}</div>
        </div>
      </div>
      <ol className="list-decimal space-y-1.5 pl-5 text-sm text-muted-foreground marker:text-amber-300">
        {action.instructions.map((t, i) => <li key={i}>{t}</li>)}
      </ol>
      {action.fields && action.fields.length > 0 && (
        <div className="overflow-hidden rounded-lg border hairline">
          <table className="w-full text-xs">
            <thead className="bg-white/[0.03] text-left text-muted-foreground"><tr><th className="px-3 py-2">Field</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Value</th></tr></thead>
            <tbody>
              {action.fields.map((f, i) => (
                <tr key={i} className="border-t hairline">
                  <td className="px-3 py-1.5">{f.field}</td>
                  <td className="px-3 py-1.5"><Badge variant={f.status === "verified" ? "default" : f.status === "manual" ? "warning" : f.status === "mismatch" || f.status === "not_found" ? "destructive" : "secondary"}>{f.status}</Badge></td>
                  <td className="max-w-[280px] truncate px-3 py-1.5 text-muted-foreground" title={f.kdp_message || f.value}>{f.kdp_message || f.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {action.screenshot && (
        <a href={`${F(pid)}/kdp/evidence/${action.screenshot}`} target="_blank" rel="noreferrer" className="block overflow-hidden rounded-lg ring-1 ring-white/10">
          <img src={`${F(pid)}/kdp/evidence/${action.screenshot}`} alt="KDP screenshot" className="max-h-64 w-full object-cover object-top" />
        </a>
      )}
      <div className="flex flex-wrap gap-2">
        {isPreview ? (
          <>
            <Button onClick={onApprovePreview} loading={busy === "preview"}><CheckCircle2 /> I inspected the preview — continue</Button>
            <Button variant="ghost" asChild><Link to={`/projects/${pid}/studio`}>Fix the manuscript instead</Link></Button>
          </>
        ) : isDup ? (
          <>
            <Button onClick={() => onDone("adopt")} loading={busy === "manual"}>Use the existing KDP draft</Button>
            <Button variant="outline" onClick={() => onDone("create_new")} loading={busy === "manual"}>Create a new title anyway</Button>
          </>
        ) : action.approve ? (
          <>
            <Button onClick={() => onApprove(action.approve!.confirmation)} loading={busy === "approve"}><CheckCircle2 /> {action.approve.label}</Button>
            <Button variant="outline" onClick={() => onDone()} loading={busy === "manual"}>I ticked it myself — continue</Button>
          </>
        ) : action.type === "status_unknown" ? (
          <>
            <Button onClick={() => onDone("dismiss")} loading={busy === "manual"}><CheckCircle2 /> Close</Button>
            <Button variant="ghost" onClick={onCheck} loading={busy === "check"}><RefreshCw /> Check again</Button>
          </>
        ) : (
          <Button onClick={() => onDone()} loading={busy === "manual"}><CheckCircle2 /> {action.type === "auth" ? "I've signed in" : "I've done this — continue"}</Button>
        )}
        {action.can_retry && <Button variant="ghost" onClick={onRetry} loading={busy === "retry"}><RefreshCw /> Retry automatically</Button>}
      </div>
      {action.type !== "auth" && action.type !== "status_unknown" && (
        <div className="flex flex-wrap items-center gap-2 border-t hairline pt-3 text-xs text-muted-foreground">
          Already published this book yourself in the KDP window?
          <Button size="sm" variant="ghost" onClick={onCheck} loading={busy === "check"}><RefreshCw /> Check my KDP Bookshelf</Button>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ steps */
const STEPS: [string, string][] = [
  ["auth", "Signed in to KDP"],
  ["details", "Book details entered & saved"],
  ["content", "Manuscript & cover uploaded"],
  ["preview", "Kindle preview inspected by you"],
  ["pricing", "Rights, territories & pricing saved"],
  ["publish", "Submitted for publishing"],
];
function StepsCard({ k }: { k: KdpState }) {
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle className="text-base">KDP workflow</CardTitle>
        {k.kdp_document_id && <span className="font-mono text-xs text-muted-foreground">KDP draft {k.kdp_document_id}</span>}
      </CardHeader>
      <CardContent className="space-y-1">
        {STEPS.map(([key, label]) => {
          const st = k.steps[key];
          const status = st?.status;
          return (
            <div key={key} className="flex items-center gap-3 rounded-lg px-2 py-2 text-sm">
              {status === "done" ? <CheckCircle2 className="size-4 text-emerald-300" /> : status === "manual" ? <Hand className="size-4 text-emerald-300" /> : status === "failed" ? <XCircle className="size-4 text-red-300" /> : status === "running" ? <Loader2 className="size-4 animate-spin text-sky-300" /> : <CircleDashed className="size-4 text-muted-foreground" />}
              <span className={cn(!status && "text-muted-foreground")}>{label}</span>
              {status === "manual" && <Badge variant="secondary">completed by you</Badge>}
              {st?.at && <span className="ml-auto text-xs text-muted-foreground">{formatDateTime(st.at)}</span>}
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}

/* ------------------------------------------------------------------ options */
const AI_LEVELS = ["None", "Some sections, with minimal or no editing", "Some sections, with extensive editing", "Entire work, with minimal or no editing", "Entire work, with extensive editing"];
function OptionsCard({ pid, k, onChange }: { pid: string; k: KdpState; onChange: (d: KdpState) => void }) {
  const o = k.publishing_options;
  const [price, setPrice] = React.useState(o.price_usd != null ? String(o.price_usd) : "");
  const [aiDetails, setAiDetails] = React.useState(o.ai_details ?? "");
  const toast = useToast();
  const put = async (body: { publishing_options?: Partial<KdpState["publishing_options"]>; confirmations?: Record<string, boolean> }) => {
    try {
      onChange(await api.put<KdpState>(`${P(pid)}/kdp/options`, body));
    } catch (e) {
      toast("error", errorText(e));
    }
  };
  const opt = (v: Partial<KdpState["publishing_options"]>) => put({ publishing_options: v });
  const r = k.pricing_rules;
  const p = Number(price);
  const priceIssue =
    price === "" ? null : isNaN(p) ? "Enter a number" : o.royalty_plan === "70" && (p < r.royalty_70.min || p > r.royalty_70.max) ? `The 70% plan requires $${r.royalty_70.min.toFixed(2)}–$${r.royalty_70.max.toFixed(2)}` : o.royalty_plan === "35" && (p < r.royalty_35_min || p > r.royalty_35_max) ? `The 35% plan requires $${r.royalty_35_min.toFixed(2)}–$${r.royalty_35_max.toFixed(2)} for this file size` : null;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Rights, pricing & distribution</CardTitle>
        <CardDescription>These answers are entered into KDP exactly as chosen. Pricing rules verified against KDP Help on {r.verified_on}.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        <Field label="Publishing rights">
          <Choice value={o.rights} onChange={(v) => opt({ rights: v })} options={[{ value: "own_copyright", label: "I own the copyright", hint: "and hold the necessary publishing rights" }, { value: "public_domain", label: "Public domain work", hint: "KDP has strict rules for these" }]} />
        </Field>
        <Field label="Did you use AI to generate text, images or translations in this book?" hint="KDP requires disclosure of AI-generated content (AI-assisted editing doesn't count).">
          <Choice value={o.ai_used === undefined ? undefined : o.ai_used ? "yes" : "no"} onChange={(v) => opt({ ai_used: v === "yes" })} options={[{ value: "no", label: "No" }, { value: "yes", label: "Yes" }]} />
        </Field>
        {o.ai_used && (
          <div className="grid gap-3 sm:grid-cols-3">
            {([["ai_text_level", "Texts"], ["ai_images_level", "Images"], ["ai_translation_level", "Translations"]] as const).map(([key, label]) => (
              <Field key={key} label={`${label}: how much is AI-generated?`}>
                <Select value={o[key] ?? ""} onChange={(e) => opt({ [key]: e.target.value || undefined })}>
                  <option value="">Answer in KDP myself</option>
                  {AI_LEVELS.map((l) => <option key={l} value={l}>{l}</option>)}
                </Select>
              </Field>
            ))}
          </div>
        )}
        {o.ai_used && (
          <Field label="AI details (what was generated and which tool)">
            <Textarea rows={2} value={aiDetails} onChange={(e) => setAiDetails(e.target.value)} onBlur={() => aiDetails !== (o.ai_details ?? "") && opt({ ai_details: aiDetails })} />
          </Field>
        )}
        <Field label="Digital Rights Management (DRM)" hint="This cannot be changed after publishing.">
          <Choice value={o.drm === undefined ? undefined : o.drm ? "yes" : "no"} onChange={(v) => opt({ drm: v === "yes" })} options={[{ value: "yes", label: "Apply DRM" }, { value: "no", label: "No DRM" }]} />
        </Field>
        <Field label="KDP Select (exclusive to Amazon for 90 days, Kindle Unlimited)">
          <Choice value={o.kdp_select === undefined ? undefined : o.kdp_select ? "yes" : "no"} onChange={(v) => opt({ kdp_select: v === "yes" })} options={[{ value: "no", label: "Don't enrol" }, { value: "yes", label: "Enrol in KDP Select" }]} />
        </Field>
        {o.kdp_select && <Checkbox checked={!!k.confirmations.kdp_select_exclusive} onChange={(v) => put({ confirmations: { kdp_select_exclusive: v } })} label="This ebook will not be available in digital form anywhere else while enrolled." />}
        <Field label="Territories">
          <Choice value={o.territories} onChange={(v) => opt({ territories: v })} options={[{ value: "worldwide", label: "All territories (worldwide rights)" }, { value: "individual", label: "Individual territories", hint: "you'll select them in KDP" }]} />
        </Field>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Royalty plan">
            <Choice value={o.royalty_plan} onChange={(v) => opt({ royalty_plan: v })} options={[{ value: "70", label: "70%", hint: `$${r.royalty_70.min}–$${r.royalty_70.max}` }, { value: "35", label: "35%", hint: `$${r.royalty_35_min}–$${r.royalty_35_max}` }]} />
          </Field>
          <Field label="List price (USD, Amazon.com)" error={priceIssue ?? undefined} hint={k.royalty_estimate_usd != null && !priceIssue ? `≈ $${k.royalty_estimate_usd.toFixed(2)} royalty per US sale${o.royalty_plan === "70" ? ` after $${r.delivery_cost_usd.toFixed(2)} delivery cost` : ""}` : "Other marketplaces are set from this price automatically by KDP."}>
            <Input inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} onBlur={() => price !== "" && !isNaN(p) && p !== o.price_usd && opt({ price_usd: p })} placeholder="4.99" />
          </Field>
        </div>
        {r.royalty_70.notes && <p className="text-xs text-muted-foreground">{r.royalty_70.notes}</p>}

        <div className="space-y-3 border-t hairline pt-4">
          <div className="text-sm font-medium">Your confirmations</div>
          {Object.entries(k.required_confirmations).map(([key, text]) => (
            <Checkbox key={key} checked={!!k.confirmations[key]} onChange={(v) => put({ confirmations: { [key]: v } })} label={text} />
          ))}
          {Object.entries(k.optional_confirmations ?? {}).length > 0 && (
            <div className="space-y-2 pt-2">
              <div className="text-xs uppercase tracking-wide text-muted-foreground">Optional: more automation</div>
              {Object.entries(k.optional_confirmations ?? {}).map(([key, text]) => (
                <Checkbox key={key} checked={!!k.confirmations[key]} onChange={(v) => put({ confirmations: { [key]: v } })} label={text} />
              ))}
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

/* ------------------------------------------------------------------ checklist */
function ChecklistCard({ pid, checks, k }: { pid: string; checks: ComplianceCheck[]; k: KdpState }) {
  const w = k.compliance.weekly;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base">
          {k.compliance.ok ? <ShieldCheck className="size-4 text-emerald-300" /> : <ShieldAlert className="size-4 text-amber-300" />} Publishing checklist
        </CardTitle>
        <CardDescription>
          Week from {new Date(w.week_start).toLocaleDateString()} (UTC): {w.drafts_created} new KDP eBook title(s) created, {w.submitted} submitted through BookPilot.
          {k.compliance.rules_overridden && " Rule overrides are active."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-1.5">
        {checks.map((c) => (
          <div key={c.id} className="flex items-start gap-2.5 rounded-lg px-2 py-1.5 text-sm">
            {c.status === "pass" ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-300" /> : c.status === "fail" ? <XCircle className={cn("mt-0.5 size-4 shrink-0", c.blocking ? "text-red-300" : "text-amber-300")} /> : c.status === "warn" ? <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-300" /> : <Hand className="mt-0.5 size-4 shrink-0 text-sky-300" />}
            <div className="min-w-0 flex-1">
              <div className="leading-snug">{c.label}</div>
              {c.status !== "pass" && <div className="text-xs text-muted-foreground">{c.message}</div>}
              <div className="flex gap-3">
                {c.status === "fail" && c.stage && STAGE_TAB[c.stage] && <Link to={`/projects/${pid}/${STAGE_TAB[c.stage]}`} className="text-xs text-emerald-300 hover:underline">Fix <ArrowRight className="inline size-3" /></Link>}
                {c.source && c.status !== "pass" && <a href={c.source} target="_blank" rel="noreferrer" className="text-xs text-muted-foreground hover:text-foreground">KDP Help <ExternalLink className="inline size-3" /></a>}
              </div>
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function AccountGuide() {
  return (
    <Card>
      <CardHeader><CardTitle className="flex items-center gap-2 text-base"><Globe2 className="size-4 text-emerald-300" /> Before connecting</CardTitle></CardHeader>
      <CardContent className="space-y-2 text-sm text-muted-foreground">
        <p>• Have a KDP account at kdp.amazon.com with <b className="text-foreground">tax interview</b> and <b className="text-foreground">payment details</b> completed. KDP blocks publishing until they are.</p>
        <p>• Keep the browser window open. You can watch every field being filled in, and take over at any time.</p>
        <p>• If Amazon's page layout changes and a field can't be filled reliably, BookPilot stops and tells you exactly what to do by hand.</p>
        <p>• KDP limits how many new titles can be created per week. BookPilot checks this before creating a draft.</p>
        <p>• Submitting is not publishing: Amazon reviews every book and decides whether it goes live.</p>
      </CardContent>
    </Card>
  );
}

/* ------------------------------------------------------------------ evidence */
function EvidenceCard({ pid, k }: { pid: string; k: KdpState }) {
  const toast = useToast();
  if (!k.evidence.length) return null;
  const ev = [...k.evidence].reverse();
  const survey = async () => {
    try {
      await api.post(`${P(pid)}/kdp/survey`);
      toast("info", "Recording the KDP page layout in the browser window (nothing is changed).");
    } catch (e) {
      toast("error", errorText(e));
    }
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Camera className="size-4" /> Evidence from KDP</CardTitle>
        <CardDescription>Screenshots and page text captured from your real KDP session at each step.</CardDescription>
        <div className="flex flex-wrap gap-2 pt-2">
          {k.kdp_document_id && k.browser.browser_open && (
            <Button size="sm" variant="ghost" onClick={survey} disabled={!!k.browser.busy} title="Read-only: opens your saved draft's pages and the category picker, records their structure, changes nothing.">
              <ScanSearch /> Record KDP page layout
            </Button>
          )}
          <Button size="sm" variant="ghost" asChild>
            <a href={`${F(pid)}/kdp/page-maps.zip`}><Download /> Download KDP page maps</a>
          </Button>
        </div>
      </CardHeader>
      <CardContent className="grid grid-cols-2 gap-3 md:grid-cols-3">
        {ev.slice(0, 18).map((e, i) => (
          <a key={i} href={e.screenshot ? `${F(pid)}/kdp/evidence/${e.screenshot}` : undefined} target="_blank" rel="noreferrer" className="group overflow-hidden rounded-lg border hairline bg-navy-950/40">
            {e.screenshot ? <img src={`${F(pid)}/kdp/evidence/${e.screenshot}`} alt="" className="h-28 w-full object-cover object-top opacity-80 group-hover:opacity-100" loading="lazy" /> : <div className="flex h-28 items-center justify-center p-2 text-[11px] text-muted-foreground">{e.text.slice(0, 120)}</div>}
            <div className="px-2 py-1.5 text-[11px]">
              <div className="truncate">{e.kind.replace(/_/g, " ")}</div>
              <div className="text-muted-foreground">{formatDateTime(e.at)}</div>
            </div>
          </a>
        ))}
      </CardContent>
    </Card>
  );
}

/* ------------------------------------------------------------------ final approval */
function FinalApproval({ open, onClose, k, onSubmit, busy }: { open: boolean; onClose: () => void; k: KdpState; onSubmit: (text: string, acks: Record<string, boolean>) => void; busy: boolean }) {
  const [acks, setAcks] = React.useState<Record<string, boolean>>({});
  const [text, setText] = React.useState("");
  React.useEffect(() => {
    if (open) {
      setAcks({});
      setText("");
    }
  }, [open]);
  const all = Object.keys(k.final_acknowledgements).every((a) => acks[a]);
  const o = k.publishing_options;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      wide
      title="Final approval — submit to Amazon KDP"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Not yet</Button>
          <Button variant="default" disabled={!all || text.trim() !== k.final_phrase} loading={busy} onClick={() => onSubmit(text, acks)}><Rocket /> Submit my book to KDP</Button>
        </>
      }
    >
      <div className="space-y-4 text-sm">
        <div className="grid grid-cols-2 gap-2 rounded-xl bg-navy-950/50 p-4 text-xs md:grid-cols-4">
          <div><div className="text-muted-foreground">Price</div><div className="text-base">${o.price_usd?.toFixed(2)}</div></div>
          <div><div className="text-muted-foreground">Royalty</div><div className="text-base">{o.royalty_plan}%{k.royalty_estimate_usd != null && ` ≈ $${k.royalty_estimate_usd.toFixed(2)}`}</div></div>
          <div><div className="text-muted-foreground">DRM</div><div className="text-base">{o.drm ? "On (permanent)" : "Off"}</div></div>
          <div><div className="text-muted-foreground">KDP Select</div><div className="text-base">{o.kdp_select ? "Enrolled" : "No"}</div></div>
        </div>
        <div className="space-y-2.5">
          {Object.entries(k.final_acknowledgements).map(([key, label]) => (
            <Checkbox key={key} checked={!!acks[key]} onChange={(v) => setAcks((a) => ({ ...a, [key]: v }))} label={label} />
          ))}
        </div>
        <Field label={`Type ${k.final_phrase} to confirm`}>
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder={k.final_phrase} className="font-mono tracking-widest" autoComplete="off" />
        </Field>
        <p className="text-xs text-muted-foreground">BookPilot re-checks the price in KDP, clicks “Publish Your Kindle eBook”, and records the status only if KDP shows a confirmation. If it can't confirm, you'll be told — it never assumes success.</p>
      </div>
    </Dialog>
  );
}
