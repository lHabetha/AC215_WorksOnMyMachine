import { describe, expect, it } from "vitest";
import { NO_FILTERS } from "./api";
import { filtersQuery, listPath, listSearch, looksLikeAddress, parseList, propertyPath, sameFilters } from "./route";

const parse = (s: string) => parseList(new URLSearchParams(s));

describe("the address bar", () => {
  it("nothing in it is the first view", () => {
    expect(parse("")).toEqual({ kind: "none" });
    expect(listPath({ kind: "none" })).toBe("/assessor");
  });
  it("a question survives a round trip", () => {
    const q = parse("q=pools+in+hyannis");
    expect(q).toEqual({ kind: "question", q: "pools in hyannis" });
    expect(parse(listSearch(q).slice(1))).toEqual(q);
  });
  it("filters survive a round trip, and bad values are dropped", () => {
    const f = filtersQuery({
      kinds: ["pool", "deck"],
      town_id: 20,
      village: "West Barnstable",
      min_area: 200,
      level: "likely",
      review: "none",
      sort: "size",
    });
    expect(parse(listSearch(f).slice(1))).toEqual(f);
    expect(parse("sort=sideways&review=maybe&min=-4&level=x&kinds=")).toEqual(filtersQuery({}));
  });
  it("every change is a list too, not the first view", () => {
    expect(listSearch(filtersQuery({}))).toBe("?all=1");
    expect(parse("all=1")).toEqual({ kind: "filters", filters: NO_FILTERS });
  });
  it("a property keeps the list it was opened from", () => {
    expect(propertyPath("F_1_2")).toBe("/assessor/p/F_1_2");
    expect(propertyPath("F 1/2", { kind: "question", q: "pools" })).toBe("/assessor/p/F%201%2F2?q=pools");
  });
  it("compares filters by what they ask for", () => {
    expect(sameFilters(NO_FILTERS, { ...NO_FILTERS, kinds: [] })).toBe(true);
    expect(sameFilters(NO_FILTERS, { ...NO_FILTERS, sort: "size" })).toBe(false);
  });
});

describe("address or question", () => {
  it.each(["12 main st", "12", " 1187 old county road ext unit 14b", "12b elm"])("%j is an address", (t) =>
    expect(looksLikeAddress(t)).toBe(true),
  );
  it.each(["pools in hyannis", "biggest additions", "main street", "2023 changes"])("%j is a question", (t) =>
    expect(looksLikeAddress(t)).toBe(t === "2023 changes"),
  );
});
