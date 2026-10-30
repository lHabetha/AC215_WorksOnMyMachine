import { describe, expect, it } from "vitest";
import { imageLine, isCoarse } from "./words";

describe("image words", () => {
  it("names the imagery and its sharpness", () => {
    expect(imageLine("sentinel2", 10)).toBe("Sentinel-2 · 10 m");
    expect(imageLine("naip", 0.6)).toBe("NAIP · 0.6 m");
    expect(imageLine("dfd_dk", 0.12)).toBe("Dataforsyningen Denmark · 0.12 m");
    expect(imageLine("de_by", 0.2)).toBe("Germany DOP (BY) · 0.2 m");
    expect(imageLine("new_source", 2.5)).toBe("new_source · 2.5 m");
    expect(imageLine(null, null)).toBeNull();
  });

  it("flags 5 m and coarser", () => {
    expect(isCoarse(10)).toBe(true);
    expect(isCoarse(5)).toBe(true);
    expect(isCoarse(0.6)).toBe(false);
    expect(isCoarse(null)).toBe(false);
  });
});
