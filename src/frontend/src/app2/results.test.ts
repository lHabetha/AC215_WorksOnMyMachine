import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import places500 from "../mocks/fixtures/v2/places-500.json";
import { TIER_ORDER } from "../lib/words";
import { byTier, keeps, MAX_SHOWN, pickPlaces, signed, withChatScopes } from "./results";
import { foldTurn, listed, type JobEvent, type Listed } from "./turn";

const view = (job: { events: unknown[] }) => foldTurn(job.events as JobEvent[]);
const tiers = (ps: Listed[]) => new Set(ps.map((p) => p.tier));

describe("pickPlaces", () => {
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
