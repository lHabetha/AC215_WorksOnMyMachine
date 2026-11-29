// This deployment's feature flags (GET /session `features`, kept in the shared store by App2Page): whether the full
// tool output is one click away, and whether cost lines are drawn (the server allows it and the user's switch is on).
import type { SessionFeatures } from "../api/client";
import { costShown, useApp2 } from "./store";

export const DEFAULT_FEATURES: SessionFeatures = {
  harness: "v2",
  show_cost: true,
  process_detail: "full",
  thinking_display: "summarized",
  polygons: false,
  lr: true,
  assessor: false,
};

export const useFeatures = (): SessionFeatures => useApp2((s) => s.features) ?? DEFAULT_FEATURES;
export const useCostShown = (): boolean => useApp2(costShown);
