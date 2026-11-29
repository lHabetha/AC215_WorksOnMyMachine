import { describe, expect, it } from "vitest";
import { NO_FILTERS } from "../../assessor/api";
import {
  atOf,
  cardOf,
  csvOf,
  listOf,
  matching,
  metaOf,
  pointsOf,
  searchOf,
  suggestOf,
  understand,
  world,
} from "./data";

const w = world();
const all = w.samples.map((s) => s.property);

describe("assessor sample data", () => {
  it("has at least 40 properties over every status and many kinds, one of them unknown to the contract", () => {
    expect(all.length).toBeGreaterThanOrEqual(40);
    expect(new Set(all.map((p) => p.status))).toEqual(new Set(["changed", "unsure", "none", "not_checked"]));
    const kinds = new Set(all.flatMap((p) => p.kinds));
    for (const k of [
      "new_building",
      "addition",
      "outbuilding",
      "pool",
      "deck",
      "solar",
      "paving",
      "dock",
      "demolition",
      "site_work",
      "other",
    ])
      expect(kinds.has(k)).toBe(true);
    expect(kinds.has("seawall")).toBe(true);
    expect(new Set(all.map((p) => p.id)).size).toBe(all.length);
  });
  it("has the null fields a client must cope with", () => {
    expect(all.some((p) => p.village === null)).toBe(true);
    expect(all.some((p) => p.area_sqft === null && p.status === "changed")).toBe(true);
    expect(all.some((p) => p.focus === null)).toBe(true);
    expect(all.some((p) => p.record.fy === null && p.record.total_val === null)).toBe(true);
    expect(all.some((p) => p.findings.some((f) => f.shape === null))).toBe(true);
    expect(all.some((p) => p.findings.some((f) => f.record_text === null))).toBe(true);
    expect(all.some((p) => p.record.records > 1)).toBe(true);
    expect(all.some((p) => p.views.length > 1)).toBe(true);
  });
  it("never carries an owner", () => {
    expect(JSON.stringify(all)).not.toMatch(/owner|own_addr|ls_book/i);
  });
  it("only status none says No visible change", () => {
    for (const p of all) expect(/no visible change/i.test(p.summary)).toBe(p.status === "none");
  });
  it("keeps finding shapes in the picture of their own view, near the parcel", () => {
    for (const p of all)
      for (const f of p.findings) {
        expect(p.views.some((v) => v.view === f.view)).toBe(true);
        for (const [x, y] of f.shape ?? []) {
          expect(x).toBeGreaterThan(-0.2);
          expect(x).toBeLessThan(1.2);
          expect(y).toBeGreaterThan(-0.2);
          expect(y).toBeLessThan(1.2);
        }
      }
  });
});

describe("the mock's answers", () => {
  it("lists changes with the likely ones first and the uncertain ones after them, never left out", () => {
    const list = listOf(w, NO_FILTERS, {}, 0, 500);
    expect(list.total).toBe(all.filter((p) => p.status === "changed" || p.status === "unsure").length);
    expect(list.likely).toBe(all.filter((p) => p.status === "changed").length);
    const firstUnsure = list.items.findIndex((c) => c.status === "unsure");
    expect(firstUnsure).toBe(list.likely);
    expect(list.items.slice(firstUnsure).every((c) => c.status === "unsure")).toBe(true);
  });
  it("pages", () => {
    const a = listOf(w, NO_FILTERS, {}, 0, 10);
    expect(a.items).toHaveLength(10);
    expect(a.next_offset).toBe(10);
    const last = listOf(w, NO_FILTERS, {}, a.total - 3, 10);
    expect(last.items).toHaveLength(3);
    expect(last.next_offset).toBeNull();
  });
  it("filters by kind, place, size, certainty and review", () => {
    const pools = matching(w, { ...NO_FILTERS, kinds: ["pool"] }, {});
    expect(pools.length).toBeGreaterThan(3);
    expect(pools.every((p) => p.kinds.includes("pool"))).toBe(true);
    expect(matching(w, { ...NO_FILTERS, village: "Hyannis" }, {}).every((p) => p.village === "Hyannis")).toBe(true);
    expect(matching(w, { ...NO_FILTERS, town_id: 351 }, {}).every((p) => p.town === "Yarmouth")).toBe(true);
    expect(matching(w, { ...NO_FILTERS, min_area: 400 }, {}).every((p) => (p.area_sqft ?? 0) >= 400)).toBe(true);
    expect(matching(w, { ...NO_FILTERS, level: "likely" }, {}).every((p) => p.status === "changed")).toBe(true);
    const id = pools[0].id;
    const reviews = { [id]: { status: "confirmed" as const, note: "", by: "Dev", at: "2026-11-28T00:00:00Z" } };
    expect(matching(w, { ...NO_FILTERS, review: "confirmed" }, reviews).map((p) => p.id)).toEqual([id]);
    expect(matching(w, { ...NO_FILTERS, review: "none" }, reviews).some((p) => p.id === id)).toBe(false);
    expect(cardOf(pools[0], reviews).review?.status).toBe("confirmed");
  });
  it("sorts by size and by address", () => {
    const size = matching(w, { ...NO_FILTERS, sort: "size" }, {}).map((p) => p.area_sqft ?? -1);
    expect(size).toEqual([...size].sort((a, b) => b - a));
    const address = matching(w, { ...NO_FILTERS, sort: "address" }, {}).map((p) => p.address);
    expect(address[0].startsWith("3 ") || address[0].startsWith("5 ")).toBe(true);
  });
  it("reads an area question, and gives everything when it cannot", () => {
    expect(understand("pools in hyannis")).toMatchObject({
      understood: true,
      words: "Pools in Hyannis",
      query: { kinds: ["pool"], village: "Hyannis", town_id: 20 },
    });
    expect(understand("biggest additions in Barnstable")).toMatchObject({
      words: "Biggest additions in Barnstable",
      query: { kinds: ["addition"], town_id: 20, village: null, sort: "size" },
    });
    expect(understand("decks in west barnstable").query.village).toBe("West Barnstable");
    const lost = searchOf(w, "what is new", {});
    expect(lost.understood).toBe(false);
    expect(lost.total).toBe(listOf(w, NO_FILTERS, {}).total);
  });
  it("suggests addresses: exact first, near numbers when the number is not there, close spellings", () => {
    const exact = suggestOf(w, "12 quahog hollow rd");
    expect(exact[0]).toMatchObject({ address: "12 Quahog Hollow Road", match: "exact" });
    const nearby = suggestOf(w, "13 quahog hollow road");
    expect(nearby.length).toBeGreaterThan(0);
    expect(nearby.every((s) => s.match === "nearby")).toBe(true);
    expect(["12 Quahog Hollow Road", "14 Quahog Hollow Road"]).toContain(nearby[0].address);
    expect(suggestOf(w, "12 quahag hollow")[0]).toMatchObject({ address: "12 Quahog Hollow Road", match: "close" });
    expect(suggestOf(w, "zzzz")).toEqual([]);
    expect(suggestOf(w, "saltmeadow", 3)).toHaveLength(3);
  });
  it("finds the parcel under a click, or nothing far from any", () => {
    const p = all[0];
    expect(atOf(w, p.lon + 0.0001, p.lat)[0].id).toBe(p.id);
    expect(atOf(w, -71.5, 42.3)).toEqual([]);
  });
  it("gives the map one point per listed property, and a CSV with the same rows", () => {
    const points = pointsOf(w, NO_FILTERS, {});
    expect(points.features).toHaveLength(listOf(w, NO_FILTERS, {}).total);
    expect(points.features[0].properties.id).toBeTruthy();
    const csv = csvOf(w, NO_FILTERS, {}).trim().split("\n");
    expect(csv).toHaveLength(points.features.length + 1);
    expect(csv[0].split(",")).toContain("address");
    expect(csv.join("\n")).toContain('"1187 Old Barnstable-Falmouth County Road Extension, Unit 14B"');
  });
  it("counts towns and kinds for /meta", () => {
    const meta = metaOf(w);
    expect(meta.towns.map((t) => t.name)).toEqual(["Barnstable", "Yarmouth"]);
    expect(meta.towns[0].villages).toContain("Hyannis");
    expect(meta.kinds.find((k) => k.kind === "pool")!.count).toBeGreaterThan(3);
    expect(meta.before.label).toBe("Spring 2023");
    expect(meta.attribution).toBe("MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts");
  });
  it("can be empty, hold one change, or hold 5,000", () => {
    expect(listOf(world("empty"), NO_FILTERS, {}).total).toBe(0);
    expect(suggestOf(world("empty"), "14 quahog").length).toBeGreaterThan(0);
    expect(listOf(world("one"), NO_FILTERS, {}).total).toBe(1);
    const many = world("many");
    expect(listOf(many, NO_FILTERS, {}).total).toBe(5000);
    expect(pointsOf(many, NO_FILTERS, {}).features).toHaveLength(5000);
    expect(new Set(many.samples.map((s) => s.property.id)).size).toBe(many.samples.length);
  });
});
