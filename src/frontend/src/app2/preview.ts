// A result's image preview (hover or keyboard focus for ~0.6 s in the results sidebar), without the DOM: where the
// card goes (just left of the row, over the map's edge, kept inside the window) and what it shows (the check's chip
// with its imagery line, or a "not checked yet" card).
import { chipUrl } from "../api/client";
import { imageLine, isCoarse } from "../lib/words";
import { imageOf } from "./imageOf";
import type { Listed } from "./turn";

export const PREVIEW_DELAY_MS = 600;
export const PREVIEW_ID = "result-preview";
export const PREVIEW_W = 240;
export const PREVIEW_H = 300; // image 224 px + caption; only used to keep the card inside the window
const GAP = 10;
const MARGIN = 8;

/** The card's top-left corner: left of the row, its middle level with the row's, inside the window. */
export function previewSpot(
  row: { left: number; top: number; height: number },
  viewport: { width: number; height: number },
  h = PREVIEW_H,
) {
  const left = Math.max(MARGIN, row.left - PREVIEW_W - GAP);
  const top = Math.min(
    Math.max(MARGIN, row.top + row.height / 2 - h / 2),
    Math.max(MARGIN, viewport.height - h - MARGIN),
  );
  return { left, top };
}

export type PreviewContent =
  { kind: "chip"; url: string; line: string | null; coarse: boolean } | { kind: "unchecked" };

/** The checked chip when there is one (the same image the process panel shows); a place the round brought with a
 * chip of its own (GET /chips/{id}) shows that; else "not checked yet". */
export function previewOf(p: Listed): PreviewContent {
  const c = p.check;
  if (!c?.chip_url)
    return p.chip_id ? { kind: "chip", url: chipUrl(p.chip_id), line: null, coarse: false } : { kind: "unchecked" };
  const img = imageOf(c);
  return { kind: "chip", url: c.chip_url, line: imageLine(img.source, img.gsd), coarse: isCoarse(img.gsd) };
}

/** Previews are for pointers that hover (a mouse, a pen); touch screens skip them. */
export const canHover = () =>
  typeof matchMedia === "function" && matchMedia("(hover: hover) and (pointer: fine)").matches;
