/* Typed client for the BookPilot backend. */

/** Backend origin. Empty (the default) = same origin as the page: the local app served by the
 * backend at http://127.0.0.1:8000, or the Vite dev proxy. On a static host such as Vercel set
 * VITE_API_URL to the public backend URL, e.g. https://bookpilot.example.com (no trailing slash). */
export const API_BASE: string = ((import.meta.env.VITE_API_URL as string | undefined) || "").trim().replace(/\/+$/, "");

/** Absolute URL for a backend path such as "/api/health" (already absolute URLs pass through). */
export function apiUrl(path: string): string {
  return path.startsWith("/") ? `${API_BASE}${path}` : path;
}

/* Login session, only used when the backend asks for a password (see backend/app/auth.py). */
export interface Session { token: string; media: string }
const SESSION_KEY = "bookpilot.session";
let session: Session | null = null;
try {
  session = JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
} catch {
  /* unreadable: sign in again */
}
export const getSession = () => session;
export function setSession(s: Session | null) {
  session = s;
  if (s) localStorage.setItem(SESSION_KEY, JSON.stringify(s));
  else localStorage.removeItem(SESSION_KEY);
}
/** Called when the backend wants a (new) login. */
export const onSignInNeeded: { current: () => void } = { current: () => {} };

/** Address for images, downloads, frames and WebSockets, which cannot send the login header. */
export function fileUrl(path: string): string {
  return apiUrl(session ? `/t/${session.media}${path}` : path);
}

/** WebSocket URL for a backend path such as "/ws". */
export function wsUrl(path: string): string {
  const url = fileUrl(path);
  return (url.startsWith("/") ? `${location.protocol}//${location.host}${url}` : url).replace(/^http/, "ws");
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  /** No BookPilot backend answered (it is not running, or this is the website only). */
  unreachable = false;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : (detail as { message?: string })?.message || `Request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

export const UNREACHABLE = "Can't reach the BookPilot backend. Making and publishing books needs the BookPilot app running on your PC.";

function unreachable(status = 0): ApiError {
  const e = new ApiError(status, UNREACHABLE);
  e.unreachable = true;
  return e;
}

/** The backend always answers /api with JSON or a file. An HTML page, or an error without JSON, comes
 * from something else: a static host such as Vercel (its page for every path, 405 for a POST) or a proxy. */
function notBackend(status: number, contentType: string): boolean {
  if (contentType.includes("application/json")) return false;
  return contentType.includes("text/html") || status >= 400;
}

async function request<T>(method: string, url: string, body?: unknown, isForm = false): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) init.body = body as FormData;
    else {
      init.body = JSON.stringify(body);
      (init.headers as Record<string, string>)["Content-Type"] = "application/json";
    }
  }
  if (session) (init.headers as Record<string, string>).Authorization = `Bearer ${session.token}`;
  let res: Response;
  try {
    res = await fetch(apiUrl(url), init);
  } catch {
    throw unreachable();
  }
  const ct = res.headers.get("content-type") || "";
  if (notBackend(res.status, ct)) throw unreachable(res.status);
  if (res.status === 401) onSignInNeeded.current();
  if (!res.ok) {
    let detail: unknown = res.statusText;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* not json */
    }
    throw new ApiError(res.status, detail);
  }
  return (ct.includes("application/json") ? res.json() : res.blob()) as Promise<T>;
}

export const api = {
  get: <T>(url: string) => request<T>("GET", url),
  post: <T>(url: string, body?: unknown) => request<T>("POST", url, body ?? {}),
  put: <T>(url: string, body?: unknown) => request<T>("PUT", url, body ?? {}),
  del: <T>(url: string) => request<T>("DELETE", url),
  form: <T>(url: string, form: FormData) => request<T>("POST", url, form, true),
};

export function uploadWithProgress<T>(url: string, form: FormData, onProgress: (pct: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", apiUrl(url));
    if (session) xhr.setRequestHeader("Authorization", `Bearer ${session.token}`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      if (notBackend(xhr.status, xhr.getResponseHeader("content-type") || "")) return reject(unreachable(xhr.status));
      if (xhr.status === 401) onSignInNeeded.current();
      let data: unknown = xhr.responseText;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        /* not json */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data as T);
      else reject(new ApiError(xhr.status, (data as { detail?: unknown })?.detail ?? data));
    };
    xhr.onerror = () => reject(unreachable());
    xhr.send(form);
  });
}

export const P = (pid: string) => apiUrl(`/api/projects/${pid}`);
/** Like P, for addresses the browser loads by itself (img, a, iframe, PDF preview). */
export const F = (pid: string) => fileUrl(`/api/projects/${pid}`);

// ---------------------------------------------------------------- types
export interface Timer {
  started_at: string;
  completed_at: string | null;
  elapsed_seconds: number;
  remaining_seconds: number;
  over_target: boolean;
  running: boolean;
  target_minutes: number;
  stopped_reason?: string | null;
}

export interface ProjectSummary {
  id: string;
  name: string;
  mode?: "publish" | "write";
  title: string;
  author: string;
  status: string;
  current_stage: string | null;
  page_count: number | null;
  original_filename: string;
  pdf_size_bytes: number;
  created_at: string;
  updated_at: string;
  cover_id: string | null;
  latest_build: { id: string; version: number } | null;
  kdp_state: string;
  kdp_state_label: string;
  timer: Timer;
  stage_counts: { completed: number; pending: number; failed: number };
  has_running_task: boolean;
  has_failed_task: boolean;
}

export interface Analysis {
  page_count: number;
  word_count: number;
  text_pages: number;
  scanned_pages: number;
  garbled_pages: number;
  image_only_pages: number;
  empty_pages: number[];
  ocr_pages: number[];
  ocr_mean_confidence: number | null;
  low_confidence_pages: { page: number; confidence: number }[];
  missing_content_pages: { page: number; reason: string }[];
  image_count: number;
  table_count: number;
  decorative_images_removed: number;
  running_heads_removed: string[];
  body_font_size: number;
  language: string;
  language_confidence: number;
  outline_entries: number;
  pdf_metadata: Record<string, string>;
  pdf_repaired: boolean;
  tesseract: { available: boolean; version?: string; error?: string };
  is_scanned_document: boolean;
}

export interface ProjectDetail extends ProjectSummary {
  analysis: Analysis | null;
  structure_info: {
    method: string;
    chapters: number;
    sections: number;
    heading_candidates: number;
    fixes: Record<string, number | boolean>;
    ai: { used: boolean; changed?: number; model?: string; error?: string };
  } | null;
  manuscript_approved_at: string | null;
  build_current: boolean;
}

export interface Task {
  id: string;
  project_id: string;
  stage: string;
  job_type: string;
  name: string;
  status: "pending" | "running" | "completed" | "failed" | "interrupted" | "cancelled" | "waiting_user";
  progress: { current: number | null; total: number | null; label: string | null };
  error: string | null;
  attempts: number;
  result: Record<string, unknown> | null;
  has_checkpoint: boolean;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  duration_s: number | null;
  resumable: boolean;
}

export interface Stage {
  key: string;
  label: string;
  kind: string;
  estimate_minutes: number;
  estimate_basis: string;
  status: "completed" | "in_progress" | "pending" | "failed";
  completed_at: string | null;
  started_at: string | null;
  error: string | null;
  retry_task_id: string | null;
}

export interface Workflow extends Timer {
  current_stage: string | null;
  stages: Stage[];
  estimated_remaining_minutes: number;
  counts: { completed: number; pending: number; failed: number };
  tasks: Task[];
  note: string;
}

export interface ChapterSummary {
  id: string;
  position: number;
  title: string;
  level: number;
  kind: "front" | "chapter" | "part" | "back";
  include: boolean;
  source_pages: number[] | null;
  /** How the chapter was found. Usually an object; older AI-written chapters stored a plain string. */
  detection: { method?: string; reason?: string; page?: number; note?: string } | string | null;
  word_count: number;
  updated_at: string;
  edited: boolean;
}

export interface Chapter extends ChapterSummary {
  content: string;
  original_content: string;
}

export interface Suggestion {
  paragraph: number;
  original: string;
  replacement: string;
  reason: string;
  context: string;
  source: string;
}

export interface Metadata {
  title: string;
  subtitle: string;
  series_name: string;
  series_number: string;
  edition: string;
  author_prefix: string;
  author_first: string;
  author_middle: string;
  author_last: string;
  contributors: { role: string; first: string; last: string }[];
  description: string;
  keywords: string[];
  categories: string[];
  language: string;
  publisher: string;
  target_audience: string;
  adult_content: boolean;
  publication_year: string;
  approved: boolean;
  approved_at: string | null;
  suggestions: {
    title: string;
    subtitle: string;
    description: string;
    keywords: string[];
    categories: { category: string; reason: string }[];
    target_audience: string;
    notes: string[];
  } | null;
  suggestion_source: string | null;
  issues: { severity: "error" | "warning"; field: string; message: string }[];
}

export interface CoverAsset {
  id: string;
  source: "generated" | "uploaded";
  style: string | null;
  params: Record<string, unknown> | null;
  width: number;
  height: number;
  size_bytes: number;
  selected: boolean;
  validation: { ok: boolean; issues: { severity: string; message: string }[] } | null;
  has_svg: boolean;
  created_at: string;
}

export interface Build {
  id: string;
  version: number;
  size_bytes: number;
  sha256: string;
  chapter_count: number;
  word_count: number;
  log: string[];
  created_at: string;
  filename: string;
  cover_id: string | null;
  is_current: boolean | null;
}

export interface Issue {
  severity: "error" | "warning" | "info";
  code: string;
  message: string;
  location: string | null;
  source: string;
  fix: { action: string; chapter_index?: number; page?: number; field?: string } | null;
}

export interface Validation {
  id: string;
  build_id: string;
  epubcheck_available: boolean;
  epubcheck_version: string | null;
  issues: Issue[];
  error_count: number;
  warning_count: number;
  passed: boolean;
  stats: Record<string, unknown>;
  created_at: string;
}

export interface ComplianceCheck {
  id: string;
  label: string;
  status: "pass" | "warn" | "fail" | "manual";
  message: string;
  blocking: boolean;
  source: string | null;
  stage: string | null;
}

export interface ManualAction {
  type: string;
  title: string;
  instructions: string[];
  fields?: { field: string; status: string; value?: string; actual?: string | null; kdp_message?: string }[];
  options?: string[];
  screenshot?: string | null;
  can_retry?: boolean;
  blocking?: boolean;
  evidence?: string;
  approve?: { confirmation: string; label: string };
}

export interface KdpState {
  id: string;
  state: string;
  state_label: string;
  kdp_document_id: string | null;
  kdp_draft_url: string | null;
  asin: string | null;
  steps: Record<string, { status: string; at: string; details: Record<string, unknown> }>;
  manual_action: ManualAction | null;
  publishing_options: {
    rights?: "own_copyright" | "public_domain";
    ai_used?: boolean;
    ai_details?: string;
    ai_text_level?: string;
    ai_images_level?: string;
    ai_translation_level?: string;
    ai_tool?: string;
    drm?: boolean;
    kdp_select?: boolean;
    territories?: "worldwide" | "individual";
    royalty_plan?: "35" | "70";
    price_usd?: number;
  };
  confirmations: Record<string, string | Record<string, string>>;
  preview_approved_at: string | null;
  final_approved_at: string | null;
  submitted_at: string | null;
  kdp_status_text: string | null;
  last_status_check_at: string | null;
  evidence: { kind: string; at: string; url: string | null; screenshot: string | null; text: string }[];
  last_error: string | null;
  browser: { browser_open?: boolean; active_project?: string | null; busy?: string | null; current_url?: string | null };
  compliance: { checks: ComplianceCheck[]; ok: boolean; blocking_count: number; weekly: { week_start: string; submitted: number; drafts_created: number }; rules_verified_on: string; rules_overridden: boolean };
  required_confirmations: Record<string, string>;
  optional_confirmations?: Record<string, string>;
  final_acknowledgements: Record<string, string>;
  final_phrase: string;
  pricing_rules: {
    royalty_70: { min: number; max: number; effective: string; notes: string };
    royalty_35_min: number;
    royalty_35_max: number;
    delivery_cost_usd: number;
    file_size_bytes: number;
    source: string;
    verified_on: string;
  };
  royalty_estimate_usd?: number;
}

export interface Activity {
  id: number;
  project_id: string | null;
  level: string;
  stage: string | null;
  message: string;
  details: Record<string, unknown> | null;
  created_at: string;
}

export interface Health {
  tesseract: { available: boolean; version?: string; error?: string };
  ollama: { available: boolean; model_installed: boolean; model: string; hint?: string; models?: string[] };
  epubcheck: { available: boolean; version?: string; reason?: string };
  playwright: { available: boolean; browser?: string; reason?: string };
  kindle_previewer: { available: boolean; path: string | null };
  disk_free_gb: number;
  platform: string;
}

// ---------------------------------------------------------------- writer mode
export interface WriterPlanSection { heading: string; point: string }
export interface WriterPlanChapter { title: string; goal: string; sections: WriterPlanSection[] }
export interface WriterEstimate { words: number; pages: number; chapters: number; tokens: number; tokens_per_s: number | null; minutes?: number }
export interface WriterPlan {
  title: string; subtitle: string; premise: string; chapters: WriterPlanChapter[];
  approved: boolean; model: string; benchmark: number | null; estimate: WriterEstimate;
  budget_minutes: number; suggested_length: string | null;
}
export type WriterTask = Task;
export interface WriterState {
  mode: "publish" | "write";
  settings?: { length: string; tone: string; audience: string; author: string; instructions: string; model: string; source?: "pdf" | "topic"; topic?: string };
  plan?: WriterPlan | null;
  progress?: { sections_total: number; sections_done: number; words: number; tokens_per_s: number | null; minutes_remaining: number | null; chapters?: { title: string; sections: number; done: number; words: number }[] };
  report?: { words: number; chapters: number; source?: "pdf" | "topic"; copied: { chapter: number; title: string; examples: string[]; count: number }[] } | null;
  lengths?: Record<string, { label: string; words: number; chapters: number }>;
  tones?: Record<string, string>;
  estimate?: WriterEstimate;
  model?: string; model_ready?: boolean; budget_minutes?: number;
  installed_models?: { name: string; size_gb: number; params?: string | null }[];
  writer_models?: { name: string; download: string; note: string }[];
  plan_book_task?: WriterTask | null; write_book_task?: WriterTask | null; finish_written_book_task?: WriterTask | null;
}
