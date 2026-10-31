import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import places500 from "../mocks/fixtures/v2/places-500.json";
import { TIER_ORDER } from "../lib/words";
import {
  byTier,
  distanceKm,
  keeps,
  MAX_SHOWN,
  nearby,
  pickPlaces,
  placeLinks,
  placeRef,
  signed,
  sizeWords,
  tierCounts,
  withChatScopes,
} from "./results";
import { foldTurn, listed, type JobEvent, type Listed } from "./turn";

const view = (job: { events: unknown[] }) => foldTurn(job.events as JobEvent[]);
const tiers = (ps: Listed[]) => new Set(ps.map((p) => p.tier));

describe("pickPlaces", () => {
  it("moves a marked place into the tier the server returned, and keeps it listed under any filter", () => {
    const v = view(golf);
    const first = pickPlaces(v, null).places.find((p) => p.tier === "sure_yes")!;
    const marks = { [first.place_id]: { mark: "no" as const, tier: "sure_no" as const } };
    const moved = pickPlaces(v, null, marks).places.find((p) => p.place_id === first.place_id)!;
    expect(moved.tier).toBe("sure_no"); // under "Sure not", not "Sure"; default would hide sure-not
    const groups = byTier(pickPlaces(v, null, marks).places);
    expect(groups.find((g) => g.tier === "sure_yes")!.places.some((p) => p.place_id === first.place_id)).toBe(false);
    expect(pickPlaces(v, "sure", marks).places.some((p) => p.place_id === first.place_id)).toBe(true);
  });

  it("follows the agent's show by default: its places, sure-not hidden, grouped most sure first", () => {
    const v = view(golf);
    const { places, filter } = pickPlaces(v, null);
    expect(filter).toBe("default");
    expect(new Set(places.map((p) => p.place_id))).toEqual(new Set(listed(v).map((p) => p.place_id)));
    expect(tiers(places).has("sure_no")).toBe(false);
    const order = places.map((p) => TIER_ORDER.indexOf(p.tier));
    expect(order).toEqual([...order].sort((a, b) => a - b));
  });

  it("All brings back sure-not from the whole round; Sure keeps sure and probable", () => {
    const v = view(golf);
    const all = pickPlaces(v, "all");
    expect(all.places).toHaveLength(100);
    expect(tiers(all.places).has("sure_no")).toBe(true);
    const sure = pickPlaces(v, "sure").places;
    expect(sure.length).toBeGreaterThan(0);
    expect(sure.every((p) => keeps("sure", p))).toBe(true);
    expect([...tiers(sure)].every((t) => ["sure_yes", "likely_yes", "unsure"].includes(t))).toBe(true);
  });

  it("keeps unsure under Sure only where the image was too coarse to be sure", () => {
    const p = { tier: "unsure", check: { capped: true } } as unknown as Listed;
    expect(keeps("sure", p)).toBe(true);
    expect(keeps("sure", { ...p, check: null })).toBe(false);
  });

  it("lists at most 250 and says how many there are", () => {
    const v = view(places500);
    const d = pickPlaces(v, null);
    expect(d.places).toHaveLength(MAX_SHOWN);
    expect(d.total).toBe(416); // the agent's note: "250 of 416 shown"
    expect(pickPlaces(v, "all").total).toBe(500);
  });

  it("is empty without a turn", () => {
    expect(pickPlaces(null, null)).toMatchObject({ places: [], total: 0, filter: "default" });
  });
});

describe("helpers", () => {
  it("groups by tier in order and signs scores", () => {
    const groups = byTier(pickPlaces(view(golf), "all").places);
    expect(groups.map((g) => g.tier)).toEqual(TIER_ORDER.filter((t) => groups.some((g) => g.tier === t)));
    expect([signed(1), signed(-0.5), signed(0), signed(null)]).toEqual(["+1", "−0.5", "0", ""]);
  });
});

describe("withChatScopes", () => {
  it("gives a refine turn the scope an earlier turn set", () => {
    const first = golf.events as JobEvent[];
    const later = { ...view(golf), scopes: {} };
    const sid = Object.keys(view(golf).scopes)[0]!;
    expect(withChatScopes(later, first).scopes[sid]?.label).toBe("Massachusetts");
  });
});

describe("a found place's page", () => {
  const places = pickPlaces(view(golf), null).places;

  it("counts places per tier", () => {
    const counts = tierCounts(places);
    expect(Object.values(counts).reduce((a, b) => a + b, 0)).toBe(places.length);
    expect(counts.sure_yes).toBe(places.filter((p) => p.tier === "sure_yes").length);
  });

  it("names a result as the agent does, and its size in words", () => {
    expect(placeRef(2, 15)).toBe("r2.15");
    expect(sizeWords(850)).toBe("850 m²");
    expect(sizeWords(32_000)).toBe("3.2 ha");
    expect(sizeWords(1_400_000)).toBe("1.4 km²");
    expect(sizeWords(null)).toBeNull();
  });

  it("lists the other places nearby, nearest first", () => {
    const p = places[0]!;
    const near = nearby(places, p, 25, 50);
    expect(near.every((x) => x.place.place_id !== p.place_id && x.km <= 25)).toBe(true);
    expect(near.map((x) => x.km)).toEqual([...near.map((x) => x.km)].sort((a, b) => a - b));
    expect(distanceKm({ lat: 42.36, lon: -71.06 }, { lat: 41.82, lon: -71.41 })).toBeCloseTo(67, 0); // Boston-Providence
  });

  it("links to the place in Google Maps' satellite view and on OpenStreetMap", () => {
    const links = placeLinks({ lat: 42.1, lon: -71.3 });
    expect(links.google).toBe("https://www.google.com/maps/@42.10000,-71.30000,600m/data=!3m1!1e3");
    expect(links.osm).toContain("mlat=42.10000&mlon=-71.30000");
  });
});
