import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import refined from "../mocks/fixtures/v2/refined.json";
import { shownRound, shownScope } from "./exportRound";
import { outsideMask } from "./placesLayer";
import { withChatScopes } from "./results";
import { foldTurn, searchArea, type JobEvent } from "./turn";

const ev = (job: { events: unknown[] }) => job.events as JobEvent[];

describe("the search area on the map", () => {
  it("is the scope's polygon, before any round has come in, and an earlier turn's for a refine turn", () => {
    const events = ev(golf);
    const v = foldTurn(events.slice(0, events.findIndex((e) => e.type === "scope") + 1));
    expect(Object.keys(v.rounds)).toHaveLength(0);
    expect(searchArea(shownScope(v))).toBe(shownScope(v)!.polygon);
    expect(searchArea(shownScope(v))).toBeTruthy();
    expect(searchArea(null)).toBeNull();
    const refinedAlone = foldTurn(ev(refined));
    const sid = shownRound(refinedAlone)!.search_id;
    const scoped = ev(golf).map((e) =>
      e.type === "scope" ? { ...e, data: { ...(e.data as object), search_id: sid } } : e,
    );
    expect(searchArea(shownScope(refinedAlone))).toBeNull();
    expect(searchArea(shownScope(withChatScopes(refinedAlone, scoped)))).toBeTruthy();
  });

  it("dims the world outside the area: one polygon with a hole per part", () => {
    const area = {
      type: "MultiPolygon",
      coordinates: [
        [
          [
            [0, 0],
            [1, 0],
            [1, 1],
            [0, 0],
          ],
        ],
        [
          [
            [5, 5],
            [6, 5],
            [6, 6],
            [5, 5],
          ],
        ],
      ],
    };
    const mask = outsideMask(area);
    expect(mask.features).toHaveLength(1);
    const rings = (mask.features[0]!.geometry as { coordinates: number[][][] }).coordinates;
    expect(rings).toHaveLength(3); // the world, then two holes
    expect(rings[1]).toEqual(area.coordinates[0]![0]);
    expect(outsideMask(null).features).toHaveLength(0);
  });
});
