import { beforeAll, describe, expect, it, vi } from "vitest";
import fx from "./__fixtures__/chat-rank-cases.json";
import { NeedsLive, pickDay, rank, staticRequest, staticUrl, type ChatItem } from "./demo";

describe("chat ranking without a server", () => {
  const items = fx.items as ChatItem[];
  it.each(fx.cases.map((c) => [c.query, c.top] as const))("ranks %j like the backend", (query, top) => {
    expect(rank(items, query, 3).map((it) => items.indexOf(it))).toEqual(top);
  });
});

describe("time travel", () => {
  const ranges: [string, string][] = [["2025-03-19", "a"], ["2025-04-02", "b"], ["2025-06-30", "c"]];
  it("uses the last recorded change on or before the day", () => {
    expect(pickDay(ranges, "2025-03-19")).toBe("a");
    expect(pickDay(ranges, "2025-04-01")).toBe("a");
    expect(pickDay(ranges, "2025-04-02")).toBe("b");
    expect(pickDay(ranges, "2026-12-31")).toBe("c");  // after the export: the file as it was then
  });
});

describe("static requests", () => {
  const recorded: Record<string, any> = {
    "demo/manifest.json": {
      version: 1, files: {
        "GET /api/digest?user=attorney": "r/digest.json", "GET /api/provider/tok": "r/portal.json",
        "GET /api/waterfall/settings": "r/wf.json", "GET /api/documents/doc-1/file": "r/a.pdf",
        "GET /api/source/note/n 1": "r/note.json",
      },
      xray: { label: "What the file showed as of {as_of}", ranges: [["2025-03-19", "r/x1.json"], ["2025-05-01", "r/x2.json"]] },
      chat: "r/chat.json", locate: "r/locate.json", provider_token: "tok",
    },
    "demo/r/digest.json": { waterfall: { expenses: [{ amount: 100 }, { amount: 50.5 }] } },
    "demo/r/portal.json": { provider_name: "Clinic" },
    "demo/r/wf.json": { gross: 1000 },
    "demo/r/note.json": { source_id: "n 1" },
    "demo/r/x1.json": { total: 1 }, "demo/r/x2.json": { total: 2 },
    "demo/r/locate.json": { "doc-1|2|exact words": { page: 2, bboxes: [[1, 2, 3, 4]] } },
    "demo/r/chat.json": { answers: { "what changed recently?": { answer: "No AI model is connected, so:\n- a fact [1]" } }, items: fx.items },
  };
  beforeAll(() => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      const body = recorded[url];
      return { ok: !!body, status: body ? 200 : 404, json: async () => body } as Response;
    }));
  });

  it("serves recorded reads, decoding paths the way the API client encodes them", async () => {
    expect((await staticRequest(`/api/source/note/${encodeURIComponent("n 1")}`)).source_id).toBe("n 1");
    expect((await staticRequest("/api/provider/tok?poll=true")).provider_name).toBe("Clinic");
    expect(await staticUrl("/api/documents/doc-1/file")).toBe("demo/r/a.pdf");
    await expect(staticRequest("/api/source/note/missing")).rejects.toThrow("Not found");
  });

  it("answers time travel for any day with that day's label", async () => {
    const x = await staticRequest("/api/attorney/xray?as_of=2025-05-20");
    expect(x).toMatchObject({ total: 2, as_of: "2025-05-20", label: "What the file showed as of 2025-05-20", stress: null });
  });

  it("finds recorded highlights and falls back to the cited page", async () => {
    expect((await staticRequest(`/api/documents/doc-1/locate?quote=${encodeURIComponent("exact words")}&page=2`)).bboxes).toHaveLength(1);
    const miss = await staticRequest(`/api/documents/doc-1/locate?quote=other&page=3`);
    expect(miss).toMatchObject({ page: 3, bboxes: [] });
  });

  it("computes the waterfall with the case's own costs, but saving needs the live server", async () => {
    const body = { gross: 1000, fee_pct: 0.25, liens: [{ name: "Clinic", amount: 300 }] };
    const r = await staticRequest("/api/waterfall", { method: "POST", body: JSON.stringify(body) });
    expect(r).toMatchObject({ costs: 150.5, fee: 250, client_net: 299.5, breakeven_gross: 600.67 });
    await expect(staticRequest("/api/waterfall", { method: "POST", body: JSON.stringify({ ...body, save: true }) })).rejects.toBeInstanceOf(NeedsLive);
    await expect(staticRequest("/api/share/links", { method: "POST", body: "{}" })).rejects.toBeInstanceOf(NeedsLive);
  });

  it("answers suggested questions from the recording and ranks any other question itself", async () => {
    const ask = (question: string, history: any[] = []) =>
      staticRequest("/api/chat", { method: "POST", body: JSON.stringify({ question, history }) });
    expect((await ask(" What changed recently? ")).answer).toBe("This is the static demo, so no AI model runs here. The verified facts that best match your question:\n- a fact [1]");
    const r = await ask("What is the insurance claim number?");
    expect(r.answer).toMatch(/static demo/);
    expect(r.citations.length).toBeGreaterThan(0);
    expect(r.citations.every((c: any) => c.source_id && c.n)).toBe(true);
  });
});
