import { describe, expect, it, vi } from "vitest";
import { roundYears, startYear } from "./yearImagery";

vi.mock("maplibre-gl", () => ({ addProtocol: vi.fn() }));

const round = (extra: Record<string, unknown>) =>
  ({ search_id: "s", round_id: "r1", n: 1, type: "initial", resolution_m: 40, results: [], ...extra }) as never;

describe("the slider's year for the round on the map", () => {
  it("no round, or a newest-year round: today (2025)", () => {
    expect(startYear(null)).toBe(2025);
    expect(startYear(roundYears(round({ year: 2025 })))).toBe(2025);
  });

  it("an older-year round: its year", () => {
    expect(roundYears(round({ year: 2019 }))).toMatchObject({ year: 2019, yearFrom: null, direction: null });
    expect(startYear(roundYears(round({ year: 2019 })))).toBe(2019);
  });

  it("a change round: both years; it starts where the found things are (gained: after, lost: before)", () => {
    const gained = roundYears(round({ year: 2024, year_from: 2018, direction: "gained" }));
    expect(gained).toMatchObject({ year: 2024, yearFrom: 2018, direction: "gained" });
    expect(startYear(gained)).toBe(2024);
    expect(startYear(roundYears(round({ year: 2024, year_from: 2018, direction: "lost" })))).toBe(2018);
  });

  it("keys on the round, so a new round sets the slider again", () => {
    expect(roundYears(round({ year: 2019 }))?.key).not.toBe(roundYears(round({ year: 2019, round_id: "r2" }))?.key);
  });

  it("keeps years in 2017-2025", () => {
    expect(roundYears(round({ year: 2031, year_from: 2009 }))).toMatchObject({ year: 2025, yearFrom: 2017 });
  });
});
