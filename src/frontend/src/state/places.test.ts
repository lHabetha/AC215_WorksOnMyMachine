import { describe, expect, it } from "vitest";
import type { Site } from "../api/client";
import { toCSV } from "../lib/export";
import { checkNote, labelNote, placeLine, placeTitle, plural } from "../lib/words";
import { osmUrl, placeKey, placesOf } from "./places";

const site = (rank: number, details: Record<string, unknown> = {}, status = "unverified"): Site => ({
  type: "Feature",
  id: `s${rank}`,
  geometry: { type: "Point", coordinates: [-71.1 - rank / 100, 42.5] },
  properties: {
    site_id: `s${rank}`,
    rank,
    similarity: 0.98 - rank / 100,
    region: "US-MA",
    cell_count: 18,
    area_m2: 115_200,
    verification: { status, confidence: null, reason: null },
    details,
  },
});

describe("placesOf", () => {
  const sites = [
    site(2, { osm: "new" }),
    site(1, { osm: "mapped", name: "Meadow Brook Golf Club", osm_ref: "osm:way/7" }),
    site(3, { osm: "example" }),
    site(4, { osm: "something else" }),
  ];

  it("keeps the search's order and reads what the map says of each place", () => {
    const places = placesOf(sites, {});
    expect(places.map((p) => [p.id, p.kind, p.name])).toEqual([
      ["s1", "mapped", "Meadow Brook Golf Club"],
      ["s2", "new", null],
      ["s3", "example", null],
      ["s4", "found", null],
    ]);
    expect(osmUrl(places[0]!.osmRef)).toBe("https://www.openstreetmap.org/way/7");
    expect(placeKey(places[0]!)).toBe("42.50000,-71.11000");
  });

  it("gives the same array for the same sites and checks", () => {
    const checks = {};
    expect(placesOf(sites, checks)).toBe(placesOf(sites, checks));
    expect(placesOf(sites, { s1: { site_id: "s1", status: "confirmed" } })).not.toBe(placesOf(sites, checks));
  });

  it("takes the agent's check over the site's own verification", () => {
    const [p] = placesOf([site(1, {}, "unverified")], { s1: { site_id: "s1", status: "rejected", reason: "a park" } });
    expect(p!.check).toMatchObject({ status: "rejected", reason: "a park" });
  });
});

describe("words", () => {
  it("names places as the prototype did", () => {
    const [mapped, fresh, example, found] = placesOf(
      [
        site(1, { osm: "mapped", name: "Lexington Golf Club" }),
        site(2, { osm: "new" }),
        site(3, { osm: "example" }),
        site(4),
      ],
      {},
    );
    expect(placeTitle(mapped!, "golf course")).toBe("Lexington Golf Club");
    expect(placeTitle(fresh!, "golf course")).toBe("Possible golf course");
    expect(placeTitle(example!, "golf course")).toBe("Unnamed golf course");
    expect(placeLine(mapped!)).toBe("Mapped, found without being shown it");
    expect(placeLine(fresh!)).toBe("Not on the map");
    expect(placeLine(found!)).toBe("Found by the vector search");
  });

  it("adds the agent's check to the line", () => {
    const [p] = placesOf([site(1, { osm: "new" })], { s1: { site_id: "s1", status: "confirmed" } });
    expect(placeLine(p!)).toBe("Not on the map. Confirmed on the aerial image");
  });

  it("sums up the labels and the checks", () => {
    const places = placesOf(
      [site(1, { osm: "mapped" }), site(2, { osm: "mapped" }), site(3, { osm: "new" }), site(4, { osm: "example" })],
      { s3: { site_id: "s3", status: "uncertain" }, s4: { site_id: "s4", status: "confirmed" } },
    );
    expect(labelNote(places)).toBe(
      "Of the top 4: 2 are mapped places the search was not shown, 1 is not on the map, 1 is an example it learned from.",
    );
    expect(checkNote(places)).toBe("Checked 2 on aerial images: 1 confirmed, 1 uncertain.");
    expect(labelNote(placesOf([site(1)], {}))).toBeNull();
  });

  it("makes plurals of the concept names", () => {
    expect(["golf course", "quarry", "parking", "farmland", "wood", "solar plant"].map((n) => plural(n))).toEqual([
      "golf courses",
      "quarries",
      "parking",
      "farmland",
      "wood",
      "solar plants",
    ]);
  });
});

describe("downloads", () => {
  it("writes one CSV row per place, with the user's marks", () => {
    const places = placesOf([site(1, { osm: "mapped", name: "Lexington, Golf Club" }), site(2, { osm: "new" })], {});
    const csv = toCSV(places, "golf course", { [placeKey(places[1]!)]: "wrong" })
      .trim()
      .split("\n");
    expect(csv[0]).toBe("rank,name,label,check,lat,lon,similarity,area_ha,region,osm,mark,google_maps");
    expect(csv[1]).toMatch(
      /^1,"Lexington, Golf Club",mapped,unverified,42\.5,-71\.11,0\.97,11\.52,US-MA,,,"https:\/\/www\.google\.com\/maps/,
    );
    expect(csv[2]).toMatch(/^2,Possible golf course,new,unverified,.*,wrong,"https:/);
  });
});
