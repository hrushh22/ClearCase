/**
 * Voice questions. The server transcribes with Whisper on Groq when it has a key (the firm's own deployment);
 * otherwise, if that fails, and always in the static demo, Whisper runs in the browser (lib/speech.worker.ts), so
 * voice works with no server and no key. Either way the text goes into the chat as if typed.
 */
import { api, mode } from "./api";

export const MODEL_MB = 41;
export type Progress = (note: string) => void;

let serverVoice: Promise<boolean> | null = null;  // whether the server has a speech model (from /api/health)
let worker: Worker | null = null;
let seq = 0;

/** Decoded, mono, 16 kHz: what Whisper expects. */
export async function toPcm16k(blob: Blob): Promise<Float32Array> {
  const ctx = new OfflineAudioContext(1, 1, 16000);
  const buf = await ctx.decodeAudioData(await blob.arrayBuffer());  // resampled to the context's rate
  if (buf.numberOfChannels === 1) return buf.getChannelData(0).slice();  // a copy: it is handed over to the worker
  const out = new Float32Array(buf.length);
  for (let c = 0; c < buf.numberOfChannels; c++) buf.getChannelData(c).forEach((v, i) => { out[i] += v / buf.numberOfChannels; });
  return out;
}

export function transcribeInBrowser(audio: Float32Array, progress: Progress = () => {}): Promise<string> {
  worker ??= new Worker(new URL("./speech.worker.ts", import.meta.url), { type: "module" });
  const w = worker;
  const id = ++seq;
  return new Promise((resolve, reject) => {
    const onMessage = (e: MessageEvent) => {
      const m = e.data;
      if (m.id !== id) return;
      if (m.loaded > 0) progress(`Loading speech recognition, once: ${Math.round(m.loaded / 1e6)} of ~${MODEL_MB} MB…`);
      else if (m.loaded === -1) progress("Transcribing in your browser…");
      if (m.text === undefined && m.error === undefined) return;
      w.removeEventListener("message", onMessage);
      if (m.error !== undefined) reject(new Error(m.error)); else resolve(m.text);
    };
    w.addEventListener("message", onMessage);
    w.postMessage({ id, audio }, [audio.buffer]);
  });
}

/** Text of a recorded question: the server's speech model when there is one, else the browser's. */
export async function speechToText(blob: Blob, token?: string, progress: Progress = () => {}): Promise<string> {
  if (!mode.isStatic() && (await (serverVoice ??= api.health().then((h) => !!h.voice, () => false)))) {
    try {
      return (await api.transcribe(blob, token)).text || "";
    } catch {
      serverVoice = Promise.resolve(false);  // its speech service refused (a revoked key, a limit): the browser takes over
    }
  }
  progress("Transcribing in your browser…");
  return transcribeInBrowser(await toPcm16k(blob), progress);
}
