import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ isStatic: true, voice: false, workers: 0, sent: [] as Float32Array[] }));

vi.mock("./api", () => ({
  mode: { isStatic: () => state.isStatic },
  api: {
    health: vi.fn(async () => ({ ok: true, voice: state.voice })),
    transcribe: vi.fn(async () => ({ text: "from the server" })),
  },
}));

// the browser pieces vitest's Node environment lacks: a worker that "hears" a fixed question, and audio decoding
class FakeWorker extends EventTarget {
  constructor() { super(); state.workers++; }
  postMessage({ id, audio }: { id: number; audio: Float32Array }) {
    state.sent.push(audio);
    const reply = (data: object) => this.dispatchEvent(Object.assign(new Event("message"), { data: { id, ...data } }));
    setTimeout(() => { reply({ loaded: 20e6 }); reply({ loaded: -1 }); reply({ text: "what is the claim number" }); });
  }
}
class FakeAudioContext {
  async decodeAudioData() {
    const left = new Float32Array([0.5, 0.25]), right = new Float32Array([-0.5, 0.75]);
    return { numberOfChannels: 2, length: 2, getChannelData: (c: number) => (c ? right : left) };
  }
}
vi.stubGlobal("Worker", FakeWorker);
vi.stubGlobal("OfflineAudioContext", FakeAudioContext);

const blob = new Blob([new Uint8Array(2000)], { type: "audio/webm" });

describe("speech to text", () => {
  beforeEach(() => { vi.resetModules(); state.workers = 0; state.sent = []; });

  it("runs in the browser in the static demo, and reports the model download", async () => {
    state.isStatic = true;
    const { speechToText } = await import("./speech");
    const notes: string[] = [];
    expect(await speechToText(blob, undefined, (n) => notes.push(n))).toBe("what is the claim number");
    expect(notes).toEqual(["Transcribing in your browser…", "Loading speech recognition, once: 20 of ~41 MB…", "Transcribing in your browser…"]);
    expect(Array.from(state.sent[0])).toEqual([0, 0.5]);  // stereo mixed down to mono
    const { api } = await import("./api");
    expect(api.transcribe).not.toHaveBeenCalled();
  });

  it("uses the server's speech model when the live server has one", async () => {
    state.isStatic = false; state.voice = true;
    const { speechToText } = await import("./speech");
    expect(await speechToText(blob, "tok")).toBe("from the server");
    const { api } = await import("./api");
    expect(api.transcribe).toHaveBeenCalledWith(blob, "tok");
    expect(state.workers).toBe(0);
  });

  it("falls back to the browser when the server's speech service fails, and stops asking it", async () => {
    state.isStatic = false; state.voice = true;
    const { speechToText } = await import("./speech");
    const { api } = await import("./api");
    vi.mocked(api.transcribe).mockClear().mockRejectedValueOnce(new Error("Transcription failed (401)"));
    expect(await speechToText(blob)).toBe("what is the claim number");
    expect(await speechToText(blob)).toBe("what is the claim number");
    expect(api.transcribe).toHaveBeenCalledTimes(1);
  });

  it("falls back to the browser when the live server has none, asking the server only once", async () => {
    state.isStatic = false; state.voice = false;
    const { speechToText } = await import("./speech");
    const { api } = await import("./api");
    vi.mocked(api.health).mockClear();
    expect(await speechToText(blob)).toBe("what is the claim number");
    expect(await speechToText(blob)).toBe("what is the claim number");
    expect(api.health).toHaveBeenCalledTimes(1);
    expect(state.workers).toBe(1);  // one worker, kept for the next question
  });
});
