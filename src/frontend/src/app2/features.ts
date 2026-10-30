// This deployment's feature flags (GET /session `features`, API 1.3.1): whether the cost and the full tool output are
// shown. Read once per page; until it answers (or on an older API) the defaults apply.
import { useEffect, useState } from "react";
import { getSession, type SessionFeatures } from "../api/client";

export const DEFAULT_FEATURES: SessionFeatures = {
  harness: "v2",
  show_cost: true,
  process_detail: "full",
  thinking_display: "summarized",
  polygons: false,
  lr: true,
};

let once: Promise<SessionFeatures> | null = null;

export function useFeatures(): SessionFeatures {
  const [f, setF] = useState(DEFAULT_FEATURES);
  useEffect(() => {
    let live = true;
    once ??= getSession().then(
      (s) => ({ ...DEFAULT_FEATURES, ...(s.features ?? {}) }),
      () => DEFAULT_FEATURES,
    );
    void once.then((x) => live && setF(x));
    return () => {
      live = false;
    };
  }, []);
  return f;
}
