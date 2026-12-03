import { useCallback, useEffect, useState } from "react";
import { Activity, Scale } from "lucide-react";
import { api, fmtAge, fmtMs } from "../lib/api";

type Stat = { count: number; errors: number; window: number; last_ms: number; p50_ms: number; p95_ms: number; max_ms: number };
type Report = {
  ok: boolean; version: string; commit: string; started_at: string; uptime_s: number;
  data: { source: string; digest_built_at: string | null; digest_age_s: number | null;
          pipeline: { running: boolean; last_started_at: string | null; last_finished_at: string | null; last_run_failed: boolean } };
  llm: { providers: string[]; replay_only: boolean };
  retrieval: { method: string; embedding_model: string | null };
  rate_limits: { enabled: boolean; rules: Record<string, { max: number; per_s: number }[]>; blocked: Record<string, number> };
  latency: Record<"http" | "pipeline" | "llm" | "mcp" | "other", Record<string, Stat>>;
  memory: { rss_mb: number | null; peak_rss_mb: number | null };
  tracing: { exporter: string; window_per_span: number };
};

const per = (s: number) => (s === 60 ? "minute" : s === 86400 ? "day" : s % 60 === 0 ? `${s / 60} min` : `${s} s`);

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="card p-4">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="mt-1 text-lg font-semibold text-slate-900">{value}</div>
      {note && <div className="mt-0.5 text-xs text-slate-500">{note}</div>}
    </div>
  );
}

// pipeline stages in the order they run; the whole sync last
const STAGE_ORDER = ["fetch", "ingest", "extract", "verify", "digest", "share-refresh", "xray", "index", "backup", "sync"];
const stageRank = (n: string) => { const i = STAGE_ORDER.indexOf(n.replace(/^pipeline /, "")); return i < 0 ? STAGE_ORDER.length - 1 : i; };
// tool calls first, then protocol messages (initialize, tools/list...)
const mcpRank = (n: string) => (n.startsWith("tools/call ") ? 0 : 1);

function Timings({ title, rows, strip, empty, order }: {
  title: string; rows: Record<string, Stat>; strip?: string; empty: string; order?: (name: string) => number;
}) {
  const names = Object.keys(rows);
  if (order) names.sort((a, b) => order(a) - order(b));
  const label = (n: string) => {
    const s = strip && n.startsWith(strip) ? n.slice(strip.length) : n;
    return s === "sync" ? "whole sync" : s;
  };
  return (
    <div className="card overflow-x-auto p-4">
      <h2 className="mb-2 text-sm font-semibold text-slate-900">{title}</h2>
      {!names.length ? <div className="text-xs text-slate-500">{empty}</div> : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr><th className="py-1 pr-3 font-medium">Name</th><th className="px-2 text-right font-medium">Count</th>
              <th className="px-2 text-right font-medium">Last</th><th className="px-2 text-right font-medium">p50</th>
              <th className="px-2 text-right font-medium">p95</th><th className="pl-2 text-right font-medium">Errors</th></tr>
          </thead>
          <tbody className="tabular-nums">
            {names.map((n) => (
              <tr key={n} className="border-t border-slate-100">
                <td className="py-1.5 pr-3 font-mono text-xs text-slate-700">{label(n)}</td>
                <td className="px-2 text-right">{rows[n].count}</td>
                <td className="px-2 text-right">{fmtMs(rows[n].last_ms)}</td>
                <td className="px-2 text-right">{fmtMs(rows[n].p50_ms)}</td>
                <td className="px-2 text-right">{fmtMs(rows[n].p95_ms)}</td>
                <td className={`pl-2 text-right ${rows[n].errors ? "text-rose-600" : ""}`}>{rows[n].errors}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** Public service status: up or not, which build, configuration and latency percentiles. Nothing about the case. */
export default function StatusPage() {
  const [r, setR] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [checked, setChecked] = useState<Date | null>(null);
  const load = useCallback(() => api.healthDetails()
    .then((x: Report) => { setR(x); setErr(null); setChecked(new Date()); })
    .catch((e) => { setErr(e.message); setChecked(new Date()); }), []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const up = !!r && !err;
  return (
    <div className="min-h-screen">
      <div className="sticky top-0 z-30 border-b border-rose-100 bg-white/80 backdrop-blur-xl">
        <div className="flex w-full items-center justify-between gap-3 px-3 py-3 sm:px-5 lg:px-8 2xl:px-12">
          <a href="#/" className="flex items-center gap-2">
            <div className="grad-bg flex h-8 w-8 items-center justify-center rounded-xl text-white shadow-md shadow-rose-200"><Scale size={17} /></div>
            <div className="font-semibold text-slate-900">ClearCase status</div>
          </a>
          <div className="text-xs text-slate-500">{checked ? `Checked ${checked.toLocaleTimeString()} · refreshes every 15 s` : "Checking…"}</div>
        </div>
      </div>
      <main className="mx-auto max-w-6xl space-y-4 px-3 py-5 sm:px-5">
        <div className={`card flex items-center gap-3 p-5 ${up ? "" : "border-rose-200"}`} role="status">
          <span className={`h-3 w-3 rounded-full ${!checked ? "bg-slate-300" : up ? "bg-emerald-500" : "bg-rose-500"}`} aria-hidden />
          <div>
            <div className="font-semibold text-slate-900">{!checked ? "Checking the service… (a free host can take a minute to wake)" : up ? "All systems up" : "The service is not answering"}</div>
            <div className="text-xs text-slate-500">
              {r ? <>Version {r.version} · commit <span className="font-mono">{r.commit}</span> · up {fmtAge(r.uptime_s)}</>
                 : err ? `${err}. A free host may be waking up; this page retries every 15 s.` : ""}
            </div>
          </div>
          <Activity className="ml-auto text-rose-400" size={20} aria-hidden />
        </div>

        {r && <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Tile label="Case data" value={r.data.source === "fixture" ? "Fictional demo case" : "Clio (read-only)"}
                  note={r.data.digest_age_s !== null ? `Digest built ${fmtAge(r.data.digest_age_s)} ago` : "No digest yet"} />
            <Tile label="Pipeline" value={r.data.pipeline.running ? "Running" : r.data.pipeline.last_run_failed ? "Last run failed" : "Idle"}
                  note={r.data.pipeline.last_finished_at ? `Last finished ${new Date(r.data.pipeline.last_finished_at).toLocaleString()}` : undefined} />
            <Tile label="Language model" value={r.llm.providers.length ? r.llm.providers.join(", ") : "None connected"}
                  note={r.llm.replay_only ? "Replaying recorded answers" : r.llm.providers.length ? "Free tiers, with failover"
                    : "Rules, and cited extractive chat answers"} />
            <Tile label="Chat retrieval" value={r.retrieval.method}
                  note={r.retrieval.embedding_model ?? "Word overlap (no embedding model)"} />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Timings title="API requests" rows={r.latency.http} empty="No requests yet." />
            <Timings title="Pipeline stages" rows={r.latency.pipeline} strip="pipeline " order={stageRank} empty="No sync since the server started." />
            <Timings title="Language-model calls" rows={r.latency.llm} strip="llm " empty="No model calls since the server started." />
            <Timings title="Retrieval and OCR" rows={r.latency.other} empty="Nothing yet." />
            <Timings title="MCP requests" rows={r.latency.mcp ?? {}} strip="tools/call " order={mcpRank}
                     empty="No MCP requests since the server started." />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <div className="card p-4">
              <h2 className="mb-2 text-sm font-semibold text-slate-900">Rate limits {r.rate_limits.enabled ? "" : "(off)"}</h2>
              <ul className="space-y-1 text-sm text-slate-700">
                {Object.entries(r.rate_limits.rules).map(([name, limits]) => (
                  <li key={name} className="flex justify-between gap-3">
                    <span><span className="font-medium">{name}</span>: {limits.map((l) => `${l.max} per ${per(l.per_s)}`).join(", ")}</span>
                    <span className="text-xs text-slate-500">{r.rate_limits.blocked[name] ?? 0} refused</span>
                  </li>
                ))}
              </ul>
            </div>
            <div className="card p-4 text-sm text-slate-700">
              <h2 className="mb-2 text-sm font-semibold text-slate-900">Server</h2>
              <div>Memory: {[r.memory.rss_mb !== null && `${r.memory.rss_mb} MB now`, r.memory.peak_rss_mb !== null && `${r.memory.peak_rss_mb} MB peak`]
                .filter(Boolean).join(", ") || "not reported"}</div>
              <div>Started {new Date(r.started_at).toLocaleString()}</div>
              <div>Traces: OpenTelemetry, exporter <span className="font-mono">{r.tracing.exporter}</span>;
                percentiles over the last {r.tracing.window_per_span} of each span since start</div>
            </div>
          </div>
        </>}
      </main>
    </div>
  );
}
