import { useEffect, useState } from "react";

export const fmtSim = (s: number) => s.toFixed(2); // a cosine, not a probability: never a percentage
export const fmtHa = (m2: number) => {
  const ha = m2 / 10_000;
  return `${ha < 10 ? ha.toFixed(1) : Math.round(ha).toLocaleString("en-US")} ha`;
};
export const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
export const fmtCoord = (lat: number, lon: number) => `${lat.toFixed(5)}, ${lon.toFixed(5)}`;

/** Seconds left until `until` (ms timestamp): ticks once a second and stops at 0. */
export function useCountdown(until: number | null) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!until) return;
    let timer: ReturnType<typeof setTimeout>;
    const tick = () => {
      const t = Date.now();
      setNow(t);
      if (t < until) timer = setTimeout(tick, Math.min(1000, until - t));
    };
    timer = setTimeout(tick, 0);
    return () => clearTimeout(timer);
  }, [until]);
  return until ? Math.max(0, Math.ceil((until - now) / 1000)) : 0;
}

export const isUrl = (v: unknown): v is string => typeof v === "string" && /^https?:\/\//.test(v);
