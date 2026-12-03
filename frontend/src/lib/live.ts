import { useEffect, useState } from "react";
import { API_BASE, api } from "./api";

/** off: no live server configured. waking: asking it (a free host can take a minute to start after sleeping).
 * ready: it answered (after `seconds`). down: no answer after a few minutes. */
export type Live = { state: "off" | "waking" | "ready" | "down"; seconds?: number; demo?: boolean };

const GIVE_UP_MS = 4 * 60_000;

/** Wakes the live server from the static demo, and says when it is ready. Each try waits up to 75 s: a sleeping
 * host holds the first request while it starts. */
export function useLiveServer(active: boolean): Live {
  const [live, setLive] = useState<Live>({ state: active && API_BASE ? "waking" : "off" });
  useEffect(() => {
    if (!active || !API_BASE) return;
    let stopped = false;
    const t0 = performance.now();
    (async () => {
      while (!stopped && performance.now() - t0 < GIVE_UP_MS) {
        const ctl = new AbortController();
        const timer = setTimeout(() => ctl.abort(), 75_000);
        try {
          const h = await api.liveHealth(ctl.signal);
          if (h?.ok) {
            if (!stopped) setLive({ state: "ready", seconds: Math.round((performance.now() - t0) / 1000), demo: !!h.demo });
            return;
          }
        } catch { /* asleep or starting */ } finally { clearTimeout(timer); }
        await new Promise((r) => setTimeout(r, 5000));
      }
      if (!stopped) setLive({ state: "down" });
    })();
    return () => { stopped = true; };
  }, [active]);
  return live;
}
