import { STATIC_BUILD, staticRequest, staticUrl } from "./demo";

export type Src = {
  fact_id?: string;
  source_type: string;
  source_id: string;
  page?: number | null;
  quote?: string | null;
  date?: string | null;
  title?: string | null;
};

export type Fact = Src & {
  fact_id: string;
  type: string;
  text: string;
  amount?: number | null;
  entity?: string | null;
  verify_status: string;
  verify_reason?: string;
  extractor: string;
  confidence?: number;
};

// The digest is a large generated document; typed loosely on purpose.
export type Digest = any;

// Where the backend lives. Empty = same origin (local: the backend serves this app).
// On GitHub Pages it is set at build time: VITE_API_BASE=https://<service>.onrender.com
export const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

// The GitHub Pages build (VITE_STATIC_DEMO=1) opens on the recorded demo case (lib/demo.ts) and moves to the live
// server when the visitor asks. The choice lasts for the browser tab.
const MODE_KEY = "clearcase.mode";
export const mode = {
  isStatic: (): boolean => { try { return STATIC_BUILD && sessionStorage.getItem(MODE_KEY) !== "live"; } catch { return STATIC_BUILD; } },
  set: (m: "live" | "static") => { try { sessionStorage.setItem(MODE_KEY, m); } catch { /* private mode */ } },
};

// sessionStorage: the sign-in lasts until the browser is closed (the server also expires it after 24 h)
const TOKEN_KEY = "clearcase.session";
const EMAIL_KEY = "clearcase.email";
export const session = {
  get: (): string | null => { try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; } },
  email: (): string | null => { try { return sessionStorage.getItem(EMAIL_KEY); } catch { return null; } },
  set: (t: string | null, email?: string | null) => {
    try {
      if (t) { sessionStorage.setItem(TOKEN_KEY, t); if (email) sessionStorage.setItem(EMAIL_KEY, email); }
      else { sessionStorage.removeItem(TOKEN_KEY); sessionStorage.removeItem(EMAIL_KEY); }
      localStorage.removeItem(TOKEN_KEY);  // tokens from the old shared-password gate
    } catch { /* private mode */ }
  },
};

/** A backend URL with the session token attached, for links opened in a new tab or fetched by pdf.js. */
export const authedUrl = (path: string) => {
  const t = session.get();
  const [p, hash] = path.split("#");
  return `${API_BASE}${p}${t ? `${p.includes("?") ? "&" : "?"}t=${encodeURIComponent(t)}` : ""}${hash ? `#${hash}` : ""}`;
};

/** Absolute link to a page of this app (hash routes work on GitHub Pages without server rewrites). */
export const appUrl = (route: string) => `${window.location.origin}${window.location.pathname}#${route}`;

/** A URL for a file the browser opens itself (PDFs): the recorded copy in the static demo, else the API with the token. */
export const fileUrl = async (path: string): Promise<string> => (mode.isStatic() && (await staticUrl(path))) || authedUrl(path);

/** The live server, whatever the mode (public endpoints only: health, status). */
async function live<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API_BASE}${path}`, init);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || body.error || `${r.status}`);
  return body as T;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  if (mode.isStatic()) return staticRequest(path, init) as Promise<T>;
  const t = session.get();
  const r = await fetch(`${API_BASE}${path}`, {
    ...init, headers: { "Content-Type": "application/json", ...(t ? { Authorization: `Bearer ${t}` } : {}), ...(init?.headers || {}) },
  });
  const body = await r.json().catch(() => ({}));
  if (r.status === 401 && !path.startsWith("/api/provider/") && !path.startsWith("/api/login") && !path.startsWith("/api/signup")) {
    session.set(null);
    window.dispatchEvent(new Event("clearcase:auth"));  // App shows the sign-in screen
  }
  if (!r.ok) throw new Error(body.detail || body.error || `${r.status}`);
  return body as T;
}

/** Raw upload (voice recordings): the body is the audio itself, no form encoding. */
async function upload(path: string, blob: Blob): Promise<any> {
  if (mode.isStatic()) throw new Error("Server transcription needs the live server");
  const t = session.get();
  const r = await fetch(`${API_BASE}${path}`, { method: "POST", body: blob,
    headers: { "Content-Type": blob.type || "audio/webm", ...(t ? { Authorization: `Bearer ${t}` } : {}) } });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || body.error || `${r.status}`);
  return body;
}

export const api = {
  health: () => req<any>("/api/health"),
  liveHealth: (signal?: AbortSignal) => live<any>("/api/health", { signal }),
  healthDetails: () => live<any>("/api/health/details"),
  demoLogin: () => live<any>("/api/demo/login", { method: "POST" }),
  login: (email: string, password: string) => req<any>("/api/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  signup: (email: string, password: string) => req<any>("/api/signup", { method: "POST", body: JSON.stringify({ email, password }) }),
  logout: (token: string) => req<any>("/api/logout", { method: "POST", headers: { Authorization: `Bearer ${token}` } }),
  me: () => req<{ email: string | null }>("/api/me"),
  status: () => req<any>("/api/status"),
  sync: (force = false) => req<any>(`/api/sync?force=${force}`, { method: "POST" }),
  digest: () => req<Digest>("/api/digest?user=attorney"),
  seen: () => req<any>("/api/views/seen?user=attorney", { method: "POST" }),
  source: (t: string, id: string) => req<any>(`/api/source/${t}/${encodeURIComponent(id)}`),
  locate: (doc: string, quote: string, page?: number | null) =>
    req<any>(`/api/documents/${doc}/locate?quote=${encodeURIComponent(quote)}${page ? `&page=${page}` : ""}`),
  waterfallSettings: () => req<any>("/api/waterfall/settings"),
  waterfall: (body: any) => req<any>("/api/waterfall", { method: "POST", body: JSON.stringify(body) }),
  waterfallReset: () => req<any>("/api/waterfall/reset", { method: "POST" }),
  providers: () => req<any[]>("/api/providers"),
  proposal: (id: string) => req<any>(`/api/share/proposal/${id}`),
  createLink: (body: any) => req<any>("/api/share/links", { method: "POST", body: JSON.stringify(body) }),
  links: () => req<any[]>("/api/share/links"),
  revoke: (token: string) => req<any>(`/api/share/links/${token}/revoke`, { method: "POST" }),
  provider: (token: string, poll = false) => req<any>(`/api/provider/${token}${poll ? "?poll=true" : ""}`),
  refreshLinks: () => req<any>("/api/share/refresh", { method: "POST" }),
  subscribe: (token: string, email: string) =>
    req<any>(`/api/provider/${token}/subscribe`, { method: "POST", body: JSON.stringify({ email }) }),
  events: () => req<any[]>("/api/events"),
  xray: (asOf?: string) => req<any>(`/api/attorney/xray${asOf ? `?as_of=${asOf}` : ""}`),
  xrayAction: (issueId: string, action_type: string, content?: string) =>
    req<any>(`/api/attorney/xray/issues/${issueId}/actions`, { method: "POST", body: JSON.stringify({ action_type, content }) }),
  chat: (question: string, history: any[]) => req<any>("/api/chat", { method: "POST", body: JSON.stringify({ question, history }) }),
  providerChat: (token: string, question: string, history: any[]) =>
    req<any>(`/api/provider/${token}/chat`, { method: "POST", body: JSON.stringify({ question, history }) }),
  transcribe: (audio: Blob, token?: string) => upload(token ? `/api/provider/${token}/transcribe` : "/api/chat/transcribe", audio),
  stressTest: (force = false) => req<any>(`/api/attorney/xray/stress-test?force=${force}`, { method: "POST" }),
};

export const money = (v?: number | null, digits = 0) =>
  v === null || v === undefined || Number.isNaN(v)
    ? "—"
    : v.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: digits, minimumFractionDigits: digits });

export const fmtDate = (d?: string | null) => {
  if (!d) return "—";
  const dt = new Date(d.length === 10 ? d + "T12:00:00" : d);
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};

export const fmtDateTime = (d?: string | null) =>
  d ? new Date(d).toLocaleString("en-US", { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" }) : "—";

/** 0.4 -> "0.4 ms", 37.2 -> "37 ms", 1530 -> "1.5 s", 61000 -> "61 s" */
export const fmtMs = (ms: number) =>
  ms >= 1000 ? `${(ms / 1000).toFixed(ms >= 10000 ? 0 : 1)} s` : `${ms < 10 ? ms.toFixed(1) : Math.round(ms)} ms`;

/** A duration in seconds, in the largest unit that reads naturally. */
export const fmtAge = (s: number | null | undefined) => {
  if (s === null || s === undefined) return "—";
  if (s < 90) return `${s} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  if (s < 172800) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} days`;
};

export const daysFrom = (d?: string | null) => {
  if (!d) return null;
  const ms = new Date(d.slice(0, 10) + "T12:00:00").getTime() - new Date(new Date().toISOString().slice(0, 10) + "T12:00:00").getTime();
  return Math.round(ms / 86400000);
};

export const SOURCE_LABEL: Record<string, string> = {
  note: "Note", communication: "Email/Call", task: "Task", calendar: "Calendar", document: "Document",
  custom_field: "Clio field", expense: "Expense", matter: "Matter", contact: "Contact",
};
