import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import { placeFeatures, positions } from "./placesLayer";
import { pickPlaces } from "./results";
import { foldTurn, type JobEvent } from "./turn";

const view = (job: { events: unknown[] }) => foldTurn(job.events as JobEvent[]);

describe("map layers", () => {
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
