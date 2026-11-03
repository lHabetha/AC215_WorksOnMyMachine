import { describe, expect, it } from "vitest";
import type { Geometry } from "geojson";
import { areaOf } from "./states";

const box = {
  type: "Polygon",
  coordinates: [
    [
      [-73.5, 41.2],
      [-69.9, 41.2],
      [-69.9, 42.9],
      [-73.5, 41.2],
    ],
  ],
};
const ma: Geometry = {
  type: "MultiPolygon",
  coordinates: [
    [
      [
        [-73.5, 42.0],
        [-70.0, 42.0],
        [-70.0, 42.7],
        [-73.5, 42.0],
      ],
    ],
  ],
};
const states = new Map<string, Geometry>([["US-MA", ma]]);
// Only the fields areaOf reads.
const scope = (s: object) => ({ id: "s", search_id: "x", label: "", ...s }) as unknown as Parameters<typeof areaOf>[0];

describe("areaOf", () => {
  it("one US state: its own outline", () => {
    expect(areaOf(scope({ kind: "regions", regions: ["US-MA"], polygon: box }), states)).toBe(ma);
  });

  it("before the outlines are in, several regions, a drawn polygon, an unknown region: the scope's polygon", () => {
    expect(areaOf(scope({ kind: "regions", regions: ["US-MA"], polygon: box }), null)).toBe(box);
    expect(areaOf(scope({ kind: "regions", regions: ["US-MA", "US-RI"], polygon: box }), states)).toBe(box);
    expect(areaOf(scope({ kind: "polygon", regions: ["US-MA"], polygon: box }), states)).toBe(box);
    expect(areaOf(scope({ kind: "regions", regions: ["FR-IDF"], polygon: box }), states)).toBe(box);
    expect(areaOf(null, states)).toBeNull();
  });
});
