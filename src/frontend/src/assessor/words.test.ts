import { describe, expect, it } from "vitest";
import type { Meta } from "./api";
import { NO_FILTERS } from "./api";
import {
  describe as title,
  dollars,
  findingSize,
  flights,
  kindLabel,
  lotSize,
  place,
  resultCount,
  sqft,
  sureness,
  tone,
  verdict,
} from "./words";

const meta = {
  kinds: [{ kind: "pool", label: "Pool", count: 3 }],
  towns: [{ id: 20, name: "Barnstable", villages: ["Hyannis"] }],
} as unknown as Meta;

describe("the sentence about a property", () => {
  it("says No visible change for status none only", () => {
    expect(verdict({ status: "none", summary: "" })).toBe("No visible change.");
    expect(verdict({ status: "none", summary: "No visible change." })).toBe("No visible change.");
    for (const status of ["not_checked", "changed", "unsure", "something_new"]) {
      for (const summary of ["", "No visible change.", "no change"]) {
        expect(verdict({ status, summary })).not.toMatch(/no (visible )?change/i);
      }
    }
  });
  it("keeps the API's own sentence otherwise", () => {
    expect(verdict({ status: "changed", summary: "Built an in-ground pool, about 450 sq ft." })).toBe(
      "Built an in-ground pool, about 450 sq ft.",
    );
    expect(verdict({ status: "not_checked", summary: "" })).toMatch(/^Not checked/);
  });
  it("an unknown status is treated as not checked, and says nothing about confidence", () => {
    expect(tone("brand_new_status")).toBe("unchecked");
    expect(sureness({ status: "not_checked", confidence_label: "High" })).toBeNull();
    expect(sureness({ status: "none", confidence_label: "High" })).toBe("High confidence");
  });
});

describe("numbers and names", () => {
  it("writes sq ft, acres and dollars", () => {
    expect(sqft(1450)).toBe("1,450 sq ft");
    expect(sqft(null)).toBeNull();
    expect(lotSize(9000)).toBe("9,000 sq ft");
    expect(lotSize(87_120)).toBe("2.0 acres");
    expect(lotSize(278_645_842)).toBe("6,397 acres");
    expect(dollars(1234500.4)).toBe("$1,234,500");
    expect(dollars(0)).toBe("$0");
    expect(dollars(null)).toBeNull();
  });
  it("gives a finding's size with its range when there is one", () => {
    expect(findingSize({ area_sqft: 450, area_low: 400, area_high: 500 })).toBe("About 450 sq ft (400 to 500)");
    expect(findingSize({ area_sqft: 450, area_low: null, area_high: null })).toBe("About 450 sq ft");
    expect(findingSize({ area_sqft: null, area_low: null, area_high: null })).toBeNull();
  });
  it("shows a kind it does not know in plain words", () => {
    expect(kindLabel(meta, "pool")).toBe("Pool");
    expect(kindLabel(meta, "tennis_court")).toBe("Tennis court");
    expect(kindLabel(null, "pool")).toBe("Pool");
  });
  it("names places and lists", () => {
    expect(place({ village: "Hyannis", town: "Barnstable" })).toBe("Hyannis, Barnstable");
    expect(place({ village: null, town: "Barnstable" })).toBe("Barnstable");
    expect(place({ village: "Barnstable", town: "Barnstable" })).toBe("Barnstable");
    expect(title(NO_FILTERS, meta)).toBe("All changes");
    expect(title({ ...NO_FILTERS, kinds: ["pool"], village: "Hyannis", town_id: 20 }, meta)).toBe("Pools in Hyannis");
    expect(title({ ...NO_FILTERS, kinds: ["pool", "deck"] }, meta)).toBe("Pools; decks, porches and patios");
    expect(title({ ...NO_FILTERS, town_id: 20 }, meta)).toBe("All changes in Barnstable");
  });
  it("counts results, with the uncertain ones named", () => {
    expect(resultCount(0, 0)).toBe("Nothing found");
    expect(resultCount(1, 1)).toBe("1 property");
    expect(resultCount(5000, 3589)).toBe("5,000 properties: 3,589 likely, 1,411 uncertain");
  });
  it("names the flights from the release, never a day", () => {
    expect(flights(null)).toMatchObject({ before: "Spring 2023", after: "Spring 2025" });
    expect(
      flights({ before: { year: 2023, label: "spring 2023" }, after: { year: 2025, label: "spring 2025" } } as Meta)
        .after,
    ).toBe("Spring 2025");
  });
});
