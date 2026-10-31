import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import { shownScope } from "./exportRound";
import { placeCamera, placeFeatures, POINT_ZOOM, positions } from "./placesLayer";
import { pickPlaces } from "./results";
import { foldTurn, type JobEvent } from "./turn";

const view = (job: { events: unknown[] }) => foldTurn(job.events as JobEvent[]);

describe("map layers", () => {
  it("outlines a whole-region scope before the first round and with it", () => {
    const events = golf.events as unknown as JobEvent[];
    const atScope = events.findIndex((e) => e.type === "scope");
    const early = foldTurn(events.slice(0, atScope + 1));
    expect(Object.keys(early.rounds)).toHaveLength(0);
    expect(shownScope(early)?.polygon).toBeTruthy();
    expect(shownScope(view(golf))?.label).toBe("Massachusetts");
    expect(shownScope(foldTurn([]))).toBeNull();
  });

  it("makes a point and an outline per place, and reads nested coordinates", () => {
    const places = pickPlaces(view(golf), null).places;
    const { points, outlines } = placeFeatures(places);
    expect(points.features).toHaveLength(places.length);
    expect(outlines.features).toHaveLength(places.filter((p) => p.geometry).length);
    expect(points.features[0]!.properties).toEqual({ id: places[0]!.place_id, tier: places[0]!.tier });
    expect(
      positions([
        [
          [
            [1, 2],
            [3, 4],
          ],
        ],
        [[[5, 6]]],
      ]),
    ).toEqual([
      [1, 2],
      [3, 4],
      [5, 6],
    ]);
  });
});

describe("placeCamera", () => {
  it("fits a place's outline, and puts a point place at z16", () => {
    const square = {
      type: "Polygon",
      coordinates: [
        [
          [-71.1, 42.3],
          [-71.0, 42.3],
          [-71.0, 42.4],
          [-71.1, 42.4],
          [-71.1, 42.3],
        ],
      ],
    };
    expect(placeCamera({ lon: -71.05, lat: 42.35, geometry: square })).toEqual({ bounds: [-71.1, 42.3, -71.0, 42.4] });
    expect(placeCamera({ lon: -71.05, lat: 42.35, geometry: null })).toEqual({
      center: [-71.05, 42.35],
      zoom: POINT_ZOOM,
    });
    expect(POINT_ZOOM).toBe(16);
  });
});
