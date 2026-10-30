import { describe, expect, it } from "vitest";
import { PREVIEW_H, PREVIEW_W, previewOf, previewSpot } from "./preview";
import type { Listed } from "./turn";

const VIEW = { width: 1600, height: 900 };

describe("previewSpot", () => {
  it("sits just left of the row, level with its middle", () => {
    const s = previewSpot({ left: 1296, top: 400, height: 50 }, VIEW);
    expect(s.left).toBe(1296 - PREVIEW_W - 10);
    expect(s.top + PREVIEW_H / 2).toBe(425);
  });

  it("stays inside the window at the top, the bottom and the left edge", () => {
    expect(previewSpot({ left: 1296, top: 2, height: 40 }, VIEW).top).toBe(8);
    expect(previewSpot({ left: 1296, top: 880, height: 40 }, VIEW).top).toBe(900 - PREVIEW_H - 8);
    expect(previewSpot({ left: 100, top: 400, height: 40 }, VIEW).left).toBe(8);
  });
});

describe("previewOf", () => {
  const place = (x: object) => ({ rank: 1, tier: "unsure", check: null, ...x }) as unknown as Listed;

  it("shows the checked chip with its imagery line, flagging coarse images", () => {
    const c = previewOf(place({ check: { chip_url: "/api/v1/chips/c1", image_source: "naip", image_gsd_m: 0.6 } }));
    expect(c).toMatchObject({ kind: "chip", url: "/api/v1/chips/c1", coarse: false });
    expect(c.kind === "chip" && c.line).toMatch(/0\.6 m/);
    const coarse = previewOf(place({ check: { chip_url: "/x", image_source: "s2", image_gsd_m: 10 } }));
    expect(coarse).toMatchObject({ coarse: true });
  });

  it("falls back to the round's own chip, then to not checked yet", () => {
    expect(previewOf(place({ chip_id: "c2" }))).toMatchObject({ kind: "chip", url: "/api/v1/chips/c2", line: null });
    expect(previewOf(place({}))).toEqual({ kind: "unchecked" });
  });
});
