import { describe, expect, it } from "vitest";
import { bearing, gridOf, nearestTown, townWords, type Towns } from "./towns";

// Four towns as public/towns.json lists them (2 decimals), one of them across a cell border from the others.
const towns: Towns = {
  name: ["Amherst", "Northampton", "Pittsfield", "Lyon"],
  lat: [42.37, 42.33, 42.45, 45.75],
  lon: [-72.52, -72.64, -73.25, 4.85],
  area: ["MA", "MA", "MA", "FR"],
};
const grid = gridOf(towns);

describe("towns", () => {
  it("names a place in a town by the town", () => {
    expect(townWords(towns, grid, { lat: 42.375, lon: -72.515 })).toBe("Amherst, MA");
  });

  it("names a place out of town by distance and direction", () => {
    // About 9 km north of Amherst.
    expect(townWords(towns, grid, { lat: 42.45, lon: -72.52 })).toBe("9 km N of Amherst, MA");
    expect(townWords(towns, grid, { lat: 45.7, lon: 4.75 })).toMatch(/km SW of Lyon, FR$/);
  });

  it("finds the nearest town across a cell border", () => {
    // In its own cell (lat 41°), with every town in the cell north of it: Northampton, 38 km, beats Amherst, 43 km.
    const n = nearestTown(towns, grid, { lat: 41.99, lon: -72.64 })!;
    expect(towns.name[n.i]).toBe("Northampton");
    expect(n.km).toBeCloseTo(37.8, 0);
  });

  it("gives up far from every town", () => {
    expect(nearestTown(towns, grid, { lat: 0, lon: -150 })).toBeNull();
    expect(townWords(towns, grid, { lat: 0, lon: -150 })).toBeNull();
  });

  it("bearing: eight compass points", () => {
    const o = { lat: 42, lon: -72 };
    expect(bearing(o, { lat: 43, lon: -72 })).toBe("N");
    expect(bearing(o, { lat: 42, lon: -71 })).toBe("E");
    expect(bearing(o, { lat: 41.3, lon: -72.9 })).toBe("SW");
  });
});
