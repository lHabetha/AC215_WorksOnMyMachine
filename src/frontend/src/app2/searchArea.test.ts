import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import refined from "../mocks/fixtures/v2/refined.json";
import { shownScope } from "./exportRound";
import { outsideMask } from "./placesLayer";
import { withChatScopes } from "./results";
import { foldTurn, searchArea, type JobEvent } from "./turn";

const ev = (job: { events: unknown[] }) => job.events as JobEvent[];

describe("the search area on the map", () => {
  it("keeps a regions scope's outline: the area the search scans", () => {
    const v = foldTurn(ev(golf));
    const scope = shownScope(v)!;
    expect(scope.kind).toBe("regions");
    expect(scope.polygon ?? null).toBeNull(); // a regions scope has no mask
    expect(searchArea(scope)?.type).toBe("MultiPolygon"); // Massachusetts and its islands
  });

  it("boxes the area in before any round has come in", () => {
    const events = ev(golf);
    const upToScope = events.slice(0, events.findIndex((e) => e.type === "scope") + 1);
    const v = foldTurn(upToScope);
    expect(Object.keys(v.rounds)).toHaveLength(0);
    expect(searchArea(shownScope(v))?.type).toBe("MultiPolygon");
  });

  it("takes a polygon scope's polygon, and the chat's earlier scope for a refine turn", () => {
    const polygon = {
      type: "Polygon",
      coordinates: [
        [
          [0, 0],
          [1, 0],
          [1, 1],
          [0, 0],
        ],
      ],
    };
    expect(searchArea({ polygon, outline: null } as never)).toBe(polygon);
    expect(searchArea(null)).toBeNull();
    const v = withChatScopes(foldTurn(ev(golf)), [...ev(golf), ...ev(refined)]);
    expect(searchArea(shownScope(v))).not.toBeNull();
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
