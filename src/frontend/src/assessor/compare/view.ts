// The compare view's geometry, with no DOM in it so it can be tested. A picture is addressed in fractions (0..1 of
// its width and of its height, y down), the way the API gives outlines and finding shapes. A View places the picture
// in a box of CSS pixels: `k` is the drawn width of the whole picture, (x, y) its top left corner. Both photos and
// the vector overlay use the same View, so they cannot drift apart.
import type { Rect, Ring } from "../api";

export interface Size {
  w: number;
  h: number;
}
export interface View {
  k: number;
  x: number;
  y: number;
}
export interface Limits {
  min: number;
  max: number;
}
export type Pt = readonly [number, number];

/** How far past one photo pixel per screen pixel the view may zoom. */
export const MAX_PIXEL_ZOOM = 4;

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** The smallest view shows the whole picture; the largest shows one photo pixel as MAX_PIXEL_ZOOM screen pixels. */
export function limits(box: Size, aspect: number, nativeWidth: number | null): Limits {
  const min = Math.max(1, Math.min(box.w, box.h / aspect));
  const max = nativeWidth && nativeWidth > 0 ? nativeWidth * MAX_PIXEL_ZOOM : min * 16;
  return { min, max: Math.max(max, min * 2) };
}

/** Keeps the zoom inside its limits and the picture over the box: no empty band on a side the picture can cover. */
export function clampView(v: View, box: Size, aspect: number, lim: Limits): View {
  const k = clamp(v.k, lim.min, lim.max);
  const h = k * aspect;
  const x = k <= box.w ? (box.w - k) / 2 : clamp(v.x, box.w - k, 0);
  const y = h <= box.h ? (box.h - h) / 2 : clamp(v.y, box.h - h, 0);
  return { k, x, y };
}

export const toScreen = (v: View, aspect: number, p: Pt): [number, number] => [
  v.x + p[0] * v.k,
  v.y + p[1] * v.k * aspect,
];
export const toPicture = (v: View, aspect: number, s: Pt): [number, number] => [
  (s[0] - v.x) / v.k,
  (s[1] - v.y) / (v.k * aspect),
];

/** Zoom by `factor`, keeping the picture point under `at` (box pixels) where it is. */
export function zoomAt(v: View, factor: number, at: Pt, box: Size, aspect: number, lim: Limits): View {
  const k = clamp(v.k * factor, lim.min, lim.max);
  const r = k / v.k;
  return clampView({ k, x: at[0] - (at[0] - v.x) * r, y: at[1] - (at[1] - v.y) * r }, box, aspect, lim);
}

export function panBy(v: View, dx: number, dy: number, box: Size, aspect: number, lim: Limits): View {
  return clampView({ k: v.k, x: v.x + dx, y: v.y + dy }, box, aspect, lim);
}

/** Two fingers: the picture points under them at the start stay under them (their midpoint exactly, their distance
 * sets the zoom). `from` is the view when the second finger came down. */
export function pinch(from: View, a0: Pt, b0: Pt, a1: Pt, b1: Pt, box: Size, aspect: number, lim: Limits): View {
  const d0 = Math.hypot(a0[0] - b0[0], a0[1] - b0[1]) || 1;
  const d1 = Math.hypot(a1[0] - b1[0], a1[1] - b1[1]) || 1;
  const m0: Pt = [(a0[0] + b0[0]) / 2, (a0[1] + b0[1]) / 2];
  const m1: Pt = [(a1[0] + b1[0]) / 2, (a1[1] + b1[1]) / 2];
  const k = clamp(from.k * (d1 / d0), lim.min, lim.max);
  const r = k / from.k;
  return clampView({ k, x: m1[0] - (m0[0] - from.x) * r, y: m1[1] - (m0[1] - from.y) * r }, box, aspect, lim);
}

/** The view that shows `rect` (picture fractions) in the middle of the box, with `pad` of the box free around it. */
export function viewOfRect(rect: Rect, box: Size, aspect: number, lim: Limits, pad = 0.12): View {
  const w = Math.max(rect.w, 1e-6);
  const h = Math.max(rect.h, 1e-6);
  const room = 1 - 2 * pad;
  const k = clamp(Math.min((box.w * room) / w, (box.h * room) / (h * aspect)), lim.min, lim.max);
  const cx = rect.x + rect.w / 2;
  const cy = rect.y + rect.h / 2;
  return clampView({ k, x: box.w / 2 - cx * k, y: box.h / 2 - cy * k * aspect }, box, aspect, lim);
}

/** The first view of a property: as large as the box allows while the whole parcel (with a margin) stays in it. A
 * picture is never cropped below "all of it fits" when no parcel outline is known. */
export function homeView(box: Size, aspect: number, lim: Limits, parcel: Rect | null): View {
  if (!parcel) return clampView({ k: lim.min, x: 0, y: 0 }, box, aspect, lim);
  // A parcel larger than the picture: fit the part of it the picture shows.
  const x0 = clamp(parcel.x, 0, 1);
  const y0 = clamp(parcel.y, 0, 1);
  const x1 = clamp(parcel.x + parcel.w, 0, 1);
  const y1 = clamp(parcel.y + parcel.h, 0, 1);
  if (x1 - x0 < 0.02 || y1 - y0 < 0.02) return clampView({ k: lim.min, x: 0, y: 0 }, box, aspect, lim);
  parcel = { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
  const cover = Math.max(box.w, box.h / aspect);
  const v = viewOfRect(parcel, box, aspect, { min: lim.min, max: Math.max(lim.min, Math.min(cover, lim.max)) }, 0.06);
  return clampView(v, box, aspect, lim);
}

/** "Look here": the finding with room around it, never closer than MAX_PIXEL_ZOOM / 2 so the photo stays readable. */
export function focusView(rect: Rect, box: Size, aspect: number, lim: Limits, nativeWidth: number | null): View {
  const readable = nativeWidth ? Math.max(lim.min, (nativeWidth * MAX_PIXEL_ZOOM) / 2) : lim.max;
  return viewOfRect(rect, box, aspect, { min: lim.min, max: Math.min(lim.max, readable) }, 0.28);
}

/** The box changed size (window, mode): the same picture point stays in the middle at the same relative zoom. */
export function resizeView(v: View, from: Size, to: Size, aspect: number, nativeWidth: number | null): View {
  const a = limits(from, aspect, nativeWidth);
  const b = limits(to, aspect, nativeWidth);
  const c = toPicture(v, aspect, [from.w / 2, from.h / 2]);
  const k = (v.k / a.min) * b.min;
  return clampView({ k, x: to.w / 2 - c[0] * k, y: to.h / 2 - c[1] * k * aspect }, to, aspect, b);
}

/** A step of the animation from `a` to `b`: the zoom moves evenly in ratio, the box centre evenly over the picture. */
export function mixView(a: View, b: View, t: number, box: Size, aspect: number): View {
  if (t <= 0) return a;
  if (t >= 1) return b;
  const k = a.k * Math.pow(b.k / a.k, t);
  const mid: Pt = [box.w / 2, box.h / 2];
  const ca = toPicture(a, aspect, mid);
  const cb = toPicture(b, aspect, mid);
  const c = [ca[0] + (cb[0] - ca[0]) * t, ca[1] + (cb[1] - ca[1]) * t];
  return { k, x: mid[0] - c[0] * k, y: mid[1] - c[1] * k * aspect };
}

export const sameView = (a: View, b: View) =>
  Math.abs(a.k - b.k) < 0.01 && Math.abs(a.x - b.x) < 0.01 && Math.abs(a.y - b.y) < 0.01;

/** The SVG transform that draws shapes given in picture fractions at the view's place. */
export const svgMatrix = (v: View, aspect: number) => `matrix(${v.k} 0 0 ${v.k * aspect} ${v.x} ${v.y})`;

export function bboxOfRings(rings: readonly Ring[]): Rect | null {
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const ring of rings)
    for (const [x, y] of ring) {
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      x0 = Math.min(x0, x);
      y0 = Math.min(y0, y);
      x1 = Math.max(x1, x);
      y1 = Math.max(y1, y);
    }
  if (x0 > x1 || y0 > y1) return null;
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

export const ringPath = (ring: Ring) =>
  ring.length ? `M${ring.map(([x, y]) => `${+x.toFixed(5)} ${+y.toFixed(5)}`).join("L")}Z` : "";

/** A round length in feet for the scale bar, at most `maxPx` wide. `widthFt` is the ground width of the picture. */
export function scaleBar(widthFt: number, k: number, maxPx = 120): { ft: number; px: number } | null {
  if (!(widthFt > 0) || !(k > 0)) return null;
  const pxPerFt = k / widthFt;
  const steps = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000];
  let ft = steps[0];
  for (const s of steps) if (s * pxPerFt <= maxPx) ft = s;
  return { ft, px: ft * pxPerFt };
}

/** The square part of a picture a small list picture shows: the place to look, with some ground around it. */
export function thumbCrop(focus: Rect | null, pad = 0.8): Rect {
  if (!focus || !(focus.w > 0) || !(focus.h > 0)) return { x: 0, y: 0, w: 1, h: 1 };
  // The change takes well over a third of the small picture, so a pool reads as a pool; never closer than an
  // eighth of the photo, which would be a handful of pixels.
  const side = clamp(Math.max(focus.w, focus.h) * (1 + 2 * pad), 0.125, 1);
  const x = clamp(focus.x + focus.w / 2 - side / 2, 0, 1 - side);
  const y = clamp(focus.y + focus.h / 2 - side / 2, 0, 1 - side);
  return { x, y, w: side, h: side };
}

/** CSS for an <img> inside a square box (overflow hidden) that shows only `crop`. Percentages, so any box size. */
export function cropStyle(crop: Rect): { width: string; left: string; top: string } {
  const pct = (n: number) => `${+(n * 100).toFixed(3)}%`;
  return { width: pct(1 / crop.w), left: pct(-crop.x / crop.w), top: pct(-crop.y / crop.w) };
}
