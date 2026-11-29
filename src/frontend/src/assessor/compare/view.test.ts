import { describe, expect, it } from "vitest";
import type { Rect } from "../api";
import {
  bboxOfRings,
  clampView,
  cropStyle,
  focusView,
  homeView,
  limits,
  MAX_PIXEL_ZOOM,
  mixView,
  panBy,
  pinch,
  resizeView,
  ringPath,
  scaleBar,
  svgMatrix,
  thumbCrop,
  toPicture,
  toScreen,
  viewOfRect,
  zoomAt,
  type Pt,
  type Size,
  type View,
} from "./view";

const box: Size = { w: 800, h: 600 };
const lim = limits(box, 1, 1024);
const near = (a: number, b: number, eps = 1e-6) => expect(Math.abs(a - b)).toBeLessThan(eps);

describe("limits and clamping", () => {
  it("the smallest view shows the whole picture, the largest stops at 4 screen pixels per photo pixel", () => {
    expect(lim.min).toBe(600);
    expect(lim.max).toBe(1024 * MAX_PIXEL_ZOOM);
    expect(limits({ w: 300, h: 900 }, 1, 1024).min).toBe(300);
    expect(limits(box, 0.5, null).min).toBe(800); // a wide picture: its height is half its width
  });
  it("a picture smaller than the box is centred; a larger one never leaves an empty band", () => {
    const small = clampView({ k: 600, x: -999, y: 50 }, box, 1, lim);
    expect(small).toEqual({ k: 600, x: 100, y: 0 });
    const large = clampView({ k: 2000, x: 300, y: -5000 }, box, 1, lim);
    expect(large.x).toBe(0);
    expect(large.y).toBe(600 - 2000);
  });
  it("panning is clamped the same way", () => {
    const v = clampView({ k: 1600, x: -400, y: -500 }, box, 1, lim);
    expect(panBy(v, 5000, 5000, box, 1, lim)).toEqual({ k: 1600, x: 0, y: 0 });
    expect(panBy(v, -10, 20, box, 1, lim)).toEqual({ k: 1600, x: -410, y: -480 });
  });
});

describe("zoom around the pointer", () => {
  const start = clampView({ k: 1600, x: -300, y: -450 }, box, 1, lim);
  it.each<[number, Pt]>([
    [1.5, [200, 150]],
    [0.8, [640, 480]],
    [2, [400, 300]],
    [1.1, [1, 599]],
  ])("x%s at %j keeps the picture point under the pointer", (factor, at) => {
    const before = toPicture(start, 1, at);
    const v = zoomAt(start, factor, at, box, 1, lim);
    const after = toPicture(v, 1, at);
    near(after[0], before[0]);
    near(after[1], before[1]);
    near(v.k, 1600 * factor);
  });
  it("stops at the limits and still clamps the picture into the box", () => {
    const out = zoomAt(start, 0.01, [10, 10], box, 1, lim);
    expect(out.k).toBe(lim.min);
    expect(out).toEqual({ k: 600, x: 100, y: 0 });
    expect(zoomAt(start, 1000, [10, 10], box, 1, lim).k).toBe(lim.max);
  });
  it("works for a picture that is not square", () => {
    const l = limits(box, 0.5, 2000);
    const s = clampView({ k: 2400, x: -200, y: -100 }, box, 0.5, l);
    const at: Pt = [333, 222];
    const p = toPicture(s, 0.5, at);
    const q = toPicture(zoomAt(s, 1.7, at, box, 0.5, l), 0.5, at);
    near(p[0], q[0]);
    near(p[1], q[1]);
  });
});

describe("pinch", () => {
  it("the midpoint of two fingers stays on the same ground and their distance sets the zoom", () => {
    const from = clampView({ k: 1500, x: -200, y: -300 }, box, 1, lim);
    const a0: Pt = [300, 300];
    const b0: Pt = [500, 300];
    const a1: Pt = [250, 320];
    const b1: Pt = [650, 320];
    const v = pinch(from, a0, b0, a1, b1, box, 1, lim);
    near(v.k, 3000);
    const ground = toPicture(from, 1, [400, 300]);
    const now = toScreen(v, 1, ground);
    near(now[0], 450);
    near(now[1], 320);
  });
});

describe("the overlay sits on the photo", () => {
  it("a shape point, the SVG matrix and the photo's CSS transform all land on the same screen pixel", () => {
    const v: View = { k: 1837.5, x: -412.25, y: -96.5 };
    const aspect = 0.75;
    const native = 1024;
    const m = svgMatrix(v, aspect)
      .match(/-?[\d.]+/g)!
      .map(Number); // a b c d e f
    for (const p of [
      [0, 0],
      [1, 1],
      [0.3127, 0.8841],
    ] as Pt[]) {
      const screen = toScreen(v, aspect, p);
      near(m[0] * p[0] + m[4], screen[0]);
      near(m[3] * p[1] + m[5], screen[1]);
      // The <img> is `native` CSS pixels wide, moved by (x, y) and scaled by k / native from its top left corner.
      const scale = v.k / native;
      near(v.x + p[0] * native * scale, screen[0]);
      near(v.y + p[1] * native * aspect * scale, screen[1]);
    }
  });
  it("toPicture undoes toScreen", () => {
    const v: View = { k: 933, x: 12, y: -77 };
    const p = toPicture(v, 1.25, toScreen(v, 1.25, [0.42, 0.17]));
    near(p[0], 0.42);
    near(p[1], 0.17);
  });
});

describe("where a property opens and Look here", () => {
  const inBox = (v: View, r: Rect, b: Size) => {
    const a = toScreen(v, 1, [r.x, r.y]);
    const c = toScreen(v, 1, [r.x + r.w, r.y + r.h]);
    return a[0] >= -0.01 && a[1] >= -0.01 && c[0] <= b.w + 0.01 && c[1] <= b.h + 0.01;
  };
  it("opens as large as the box allows with the whole parcel in it", () => {
    const parcel: Rect = { x: 0.3, y: 0.25, w: 0.4, h: 0.5 };
    const v = homeView(box, 1, lim, parcel);
    expect(inBox(v, parcel, box)).toBe(true);
    expect(v.k).toBeGreaterThan(lim.min); // not just "everything": no empty bands beside the photo
    expect(v.k).toBeLessThanOrEqual(800); // never closer than filling the box
  });
  it("a very small parcel fills the box at most; a very wide one shows all of the picture's width", () => {
    const tiny = homeView(box, 1, lim, { x: 0.48, y: 0.48, w: 0.04, h: 0.04 });
    expect(tiny.k).toBe(800);
    const wide: Rect = { x: 0.02, y: 0.44, w: 0.96, h: 0.12 };
    const v = homeView(box, 1, lim, wide);
    expect(inBox(v, wide, box)).toBe(true);
  });
  it("with no outline, or one larger than the picture, it still shows a sensible whole", () => {
    expect(homeView(box, 1, lim, null)).toEqual({ k: 600, x: 100, y: 0 });
    const v = homeView(box, 1, lim, { x: -2, y: 0.2, w: 5, h: 0.5 });
    expect(v.k).toBeGreaterThanOrEqual(lim.min);
    expect(v.k).toBeLessThanOrEqual(800);
  });
  it("Look here puts the finding in the middle with room around it", () => {
    const finding: Rect = { x: 0.42, y: 0.4, w: 0.08, h: 0.05 };
    const v = focusView(finding, box, 1, lim, 1024);
    const centre = toScreen(v, 1, [0.46, 0.425]);
    near(centre[0], 400, 0.5);
    near(centre[1], 300, 0.5);
    expect(inBox(v, finding, box)).toBe(true);
    const drawn = finding.w * v.k;
    expect(drawn).toBeLessThanOrEqual(box.w * 0.45); // room on both sides
    expect(v.k).toBeLessThanOrEqual((1024 * MAX_PIXEL_ZOOM) / 2); // the photo stays readable
  });
  it("a finding at the picture's edge is shown whole even though it cannot be centred", () => {
    const edge: Rect = { x: 0.0, y: 0.9, w: 0.06, h: 0.08 };
    expect(inBox(focusView(edge, box, 1, lim, 1024), edge, box)).toBe(true);
  });
  it("viewOfRect copes with an empty rectangle", () => {
    const v = viewOfRect({ x: 0.5, y: 0.5, w: 0, h: 0 }, box, 1, lim);
    expect(Number.isFinite(v.k) && Number.isFinite(v.x) && Number.isFinite(v.y)).toBe(true);
  });
});

describe("resize and animation", () => {
  it("a new box keeps the same ground in the middle at the same relative zoom", () => {
    const v = clampView({ k: 1800, x: -500, y: -700 }, box, 1, lim);
    const to: Size = { w: 400, h: 600 };
    const mid = toPicture(v, 1, [400, 300]);
    const r = resizeView(v, box, to, 1, 1024);
    const now = toPicture(r, 1, [200, 300]);
    near(now[0], mid[0]);
    near(now[1], mid[1]);
    near(r.k / limits(to, 1, 1024).min, v.k / lim.min);
  });
  it("the animation starts and ends exactly on its two views and moves the zoom evenly in ratio", () => {
    const a: View = { k: 600, x: 100, y: 0 };
    const b: View = { k: 2400, x: -700, y: -900 };
    expect(mixView(a, b, 0, box, 1)).toBe(a);
    expect(mixView(a, b, 1, box, 1)).toBe(b);
    near(mixView(a, b, 0.5, box, 1).k, 1200);
  });
});

describe("small things", () => {
  it("the scale bar is a round number of feet, never wider than asked", () => {
    expect(scaleBar(200, 800)).toEqual({ ft: 20, px: 80 });
    expect(scaleBar(200, 4000)).toEqual({ ft: 5, px: 100 });
    expect(scaleBar(0, 800)).toBeNull();
  });
  it("the bounding box of rings ignores broken points", () => {
    expect(bboxOfRings([])).toBeNull();
    const b = bboxOfRings([
      [
        [0.2, 0.3],
        [0.6, 0.3],
        [NaN, 2],
        [0.6, 0.9],
      ],
    ])!;
    near(b.x, 0.2);
    near(b.y, 0.3);
    near(b.w, 0.4);
    near(b.h, 0.6);
  });
  it("ring paths are closed", () => {
    expect(
      ringPath([
        [0, 0],
        [1, 0],
        [1, 1],
      ]),
    ).toBe("M0 0L1 0L1 1Z");
    expect(ringPath([])).toBe("");
  });
  it("a list picture shows the place to look as a square inside the photo", () => {
    expect(thumbCrop(null)).toEqual({ x: 0, y: 0, w: 1, h: 1 });
    const c = thumbCrop({ x: 0.9, y: 0.05, w: 0.08, h: 0.04 });
    expect(c.w).toBe(c.h);
    expect(c.x).toBeGreaterThanOrEqual(0);
    expect(c.x + c.w).toBeLessThanOrEqual(1 + 1e-9);
    expect(c.y).toBeGreaterThanOrEqual(0);
    expect(cropStyle({ x: 0.25, y: 0.5, w: 0.5, h: 0.5 })).toEqual({ width: "200%", left: "-50%", top: "-100%" });
  });
});
