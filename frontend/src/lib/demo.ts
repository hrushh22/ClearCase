/**
 * The static demo (the GitHub Pages build): the app's API calls answered from files that
 * backend/app/static_demo.py recorded from the real API on the fictional demo case. The demo opens at once, at any
 * hour, while the free live server sleeps. Reads come from the files; time travel, quote highlights, the waterfall
 * and chat are worked out here; anything that changes state (sharing, saving, rebuilding) needs the live server.
 */
import { breakevenGross, compute } from "./waterfall";

export const STATIC_BUILD = import.meta.env.VITE_STATIC_DEMO === "1";
const BASE = "demo/";

type Manifest = {
  version: number; built_at: string; commit: string; case: string; facts: number;
  files: Record<string, string>;
  xray: { label: string; ranges: [string, string][] };
  chat: string; locate: string; provider_token: string;
};

export class NeedsLive extends Error {
  constructor(what = "This") {
    super(`${what} needs the live server. This is the static demo; use "Go live" at the top once the server is awake.`);
    this.name = "NeedsLive";
  }
}

let manifest: Promise<Manifest> | null = null;
const files = new Map<string, Promise<any>>();

export const loadManifest = () =>
  (manifest ??= fetch(BASE + "manifest.json").then((r) => (r.ok ? r.json() : Promise.reject(new Error(`static demo missing (${r.status})`)))));

const file = (name: string) => {
  if (!files.has(name)) files.set(name, fetch(BASE + name).then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${r.status}`)))));
  return files.get(name)!;
};

const decode = (s: string) => { try { return decodeURIComponent(s); } catch { return s; } };

/** URL of a recorded binary (the PDFs), or null. */
export async function staticUrl(path: string): Promise<string | null> {
  const f = (await loadManifest()).files[`GET ${decode(path)}`];
  return f ? BASE + f : null;
}

export async function staticRequest(path: string, init?: RequestInit): Promise<any> {
  const m = await loadManifest();
  const method = (init?.method || "GET").toUpperCase();
  const [p, qs = ""] = path.split("?");
  const q = new URLSearchParams(qs);
  const body = init?.body ? JSON.parse(String(init.body)) : {};

  if (method === "GET" && p === "/api/attorney/xray" && q.get("as_of")) return xrayAsOf(m, q.get("as_of")!);
  const loc = p.match(/^\/api\/documents\/([^/]+)\/locate$/);
  if (method === "GET" && loc) return locate(m, decode(loc[1]), q.get("quote") || "", q.get("page"));
  if (method === "POST" && p === "/api/waterfall") {
    if (body.save) throw new NeedsLive("Saving a scenario");
    return waterfall(m, body);
  }
  if (method === "POST" && p === "/api/waterfall/reset") return file(m.files["GET /api/waterfall/settings"]);
  if (method === "POST" && p === "/api/chat") return attorneyChat(m, String(body.question || ""), body.history || []);
  if (method === "POST" && /^\/api\/provider\/[^/]+\/chat$/.test(p))
    return { answer: "The assistant needs the live server, which is asleep right now. Everything shared with you is on this page.", citations: [], offline: true };
  if (method === "POST" && p === "/api/views/seen") return { ok: true };

  const key = method === "GET" && p.startsWith("/api/provider/") ? `GET ${decode(p)}` : `${method} ${decode(path)}`;  // ?poll=true: same page
  if (m.files[key]) return file(m.files[key]);
  if (method === "GET") throw new Error("Not found in the static demo");
  throw new NeedsLive();
}

/** Time travel: the last recorded day on or before `day` (days repeat until the file changes). */
export function pickDay(ranges: [string, string][], day: string): string {
  let name = ranges[0][1];
  for (const [from, f] of ranges) { if (from <= day) name = f; else break; }
  return name;
}

async function xrayAsOf(m: Manifest, day: string) {
  const x = await file(pickDay(m.xray.ranges, day));
  return { ...x, as_of: day, label: m.xray.label.replace("{as_of}", day), stress: null };
}

async function locate(m: Manifest, doc: string, quote: string, page: string | null) {
  const boxes = await file(m.locate);
  return boxes[`${doc}|${page || ""}|${quote}`]
    ?? { page: Number(page) || 1, bboxes: [], note: "No highlight for this quote in the static demo; showing the cited page." };
}

async function waterfall(m: Manifest, body: any) {
  const d = await file(m.files["GET /api/digest?user=attorney"]);
  const res: any = compute({ gross: Number(body.gross), fee_pct: body.fee_pct ?? 1 / 3, liens: body.liens || [],
                             expenses: body.expenses ?? d.waterfall.expenses.map((e: any) => e.amount) });
  res.breakeven_gross = breakevenGross(res.fee_pct, res.costs, res.lien_total);
  return res;
}

// ---------------------------------------------------------------- chat without a model (backend/app/chat.py)
const STOP = new Set(("a an the of to in on for and or is are was were be been do does did what when where who why how which with "
  + "this that it its at by from as about any there their his her he she they we our you your i me my can could "
  + "should would will has have had tell show give case file please").split(" "));

export type ChatItem = { kind: string; fact_id: string; type: string; text: string; date?: string | null; entity?: string | null;
  source_type: string; source_id: string; page?: number | null; quote?: string | null; verify_status?: string | null };

export const terms = (text: string) => ((text || "").toLowerCase().match(/[a-z0-9$]+/g) || []).filter((w) => !STOP.has(w) && w.length > 1);
const docText = (it: ChatItem) => `${it.text} ${it.entity || ""} ${it.type} ${it.quote || ""}`;
const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/** The server's word-overlap ranking (chat.rank, method "lexical"): shared words count 3, prefixes 1, plus a
 * small bonus for supported and dated items; ties keep the earlier date. */
export function rank(items: ChatItem[], query: string, k: number): ChatItem[] {
  const q = new Set(terms(query));
  const scored = items.map((it) => {
    const words = new Set(terms(docText(it)));
    let s = 0;
    for (const w of q) {
      if (words.has(w)) s += 3;
      for (const x of words) if (x.startsWith(w)) { s += 1; break; }
    }
    return { it, s: s + (it.verify_status === "supported" ? 1 : 0) + (it.date ? 0.5 : 0) };
  });
  scored.sort((a, b) => b.s - a.s || cmp(a.it.date || "", b.it.date || ""));
  const top = scored.filter((x) => x.s > 1).slice(0, k);
  return (top.length ? top : scored.slice(0, Math.min(k, 12))).map((x) => x.it);
}

const LEAD = "This is the static demo, so no AI model runs here. The verified facts that best match your question:";

async function attorneyChat(m: Manifest, question: string, history: { role: string; text: string }[]) {
  const c = await file(m.chat);
  const cached = c.answers[question.trim().toLowerCase()];
  // recorded from the server with no model (its hybrid ranking); only the opening line is the server's own
  if (cached && !history.length) return { ...cached, answer: cached.answer.replace(/^[^\n]*/, LEAD) };
  const query = [question, ...history.slice(-2).filter((h) => h.role === "user").map((h) => h.text)].join(" ");
  const top = rank(c.items, query, 3);
  if (!top.length) return { answer: "I couldn't find that in the verified case file.", citations: [], extractive: true };
  return {
    answer: LEAD + "\n" + top.map((it, i) => `- ${it.text.slice(0, 240)} [${i + 1}]`).join("\n"),
    citations: top.map((it, i) => ({ n: i + 1, fact_id: it.fact_id, source_type: it.source_type, source_id: it.source_id,
                                       page: it.page, quote: it.quote, text: it.text.slice(0, 160), kind: it.kind })),
    extractive: true,
  };
}
