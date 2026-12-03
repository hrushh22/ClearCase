/// <reference lib="webworker" />
// Speech to text in the browser: Whisper (tiny, English) through Transformers.js and ONNX Runtime Web. The model
// (about 41 MB) is downloaded from the Hugging Face Hub the first time and kept in the browser's cache; the audio
// never leaves the device. Runs in a worker so the page stays responsive while it loads and transcribes.
import { env, pipeline } from "@huggingface/transformers";

export const MODEL = "onnx-community/whisper-tiny.en";
env.allowLocalModels = false;

let asr: Promise<any> | null = null;

self.onmessage = async (e: MessageEvent<{ id: number; audio: Float32Array }>) => {
  const { id, audio } = e.data;
  const post = (msg: object) => self.postMessage({ id, ...msg });
  try {
    asr ??= pipeline("automatic-speech-recognition", MODEL, {
      dtype: "q8",
      device: "wasm",
      progress_callback: (p: any) => p.status === "progress_total" && post({ loaded: p.loaded }),
    });
    const run = await asr;
    post({ loaded: -1 });
    // recordings stop at 90 s; Whisper hears 30 s at a time
    const out = await run(audio, audio.length > 30 * 16000 ? { chunk_length_s: 30, stride_length_s: 5 } : {});
    post({ text: String(out.text || "").trim() });
  } catch (err: any) {
    asr = null;  // a failed download is tried again next time
    post({ error: String(err?.message || err) });
  }
};
