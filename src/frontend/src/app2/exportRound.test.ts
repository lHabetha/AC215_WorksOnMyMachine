import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import places500 from "../mocks/fixtures/v2/places-500.json";
import {
  ENERGY_COLUMNS,
  EXPORT_COLUMNS,
  exportName,
  exportRows,
  roundPlaces,
  shownRound,
  toRoundCSV,
  toRoundJSON,
} from "./exportRound";
import { foldTurn, listed, type JobEvent } from "./turn";

const view = (job: { events: unknown[] }) => foldTurn(job.events as JobEvent[]);

describe("exportRound", () => {
  it("exports every result of the shown round, sure-not included, in search order", () => {
    const v = view(golf);
    const round = shownRound(v)!;
    expect(round.round_id).toBe(v.show!.round_id);
    const rows = exportRows(v);
    expect(rows).toHaveLength(round.results.length);
    expect(rows.length).toBeGreaterThan(listed(v).length); // the shown list hides sure-not
    expect(rows.some((r) => r.tier === "sure_no")).toBe(true);
    expect(rows.map((r) => r.rank)).toEqual([...rows.map((r) => r.rank)].sort((a, b) => Number(a) - Number(b)));
    expect(rows[0]).toMatchObject({ round: round.n, type: round.type, resolution_m: 40, year: 2025 });
  });

  it("takes tiers, scores and reasons from the latest check", () => {
    const v = view(golf);
    const checked = roundPlaces(v).find((p) => p.check)!;
    const row = exportRows(v).find((r) => r.ref === checked.place_id)!;
    expect(row.tier).toBe(checked.check!.label);
    expect(row.check_score).toBe(checked.check!.score);
    expect(row.reason).toBe(checked.check!.reason);
  });

  it("writes all 500 places of a big round, not only the 250 shown", () => {
    const v = view(places500);
    expect(exportRows(v)).toHaveLength(500);
    expect(listed(v).length).toBeLessThanOrEqual(250);
  });

  it("writes CSV with the columns and quotes commas", () => {
    const v = view(golf);
    const lines = toRoundCSV(v).trimEnd().split("\n");
    expect(lines[0]).toBe(EXPORT_COLUMNS.join(","));
    expect(lines).toHaveLength(exportRows(v).length + 1);
    const withComma = exportRows(v).find((r) => String(r.reason ?? "").includes(","));
    if (withComma) expect(toRoundCSV(v)).toContain(`"${withComma.reason}"`);
  });

  it("adds the capacity columns only when the round has energy facts", () => {
    const v = view(golf);
    expect(toRoundCSV(v).split("\n")[0]).not.toContain("capacity_mw");
    const round = shownRound(v)!;
    const first = round.results[0];
    const energy = {
      category: "solar_pv" as const,
      capacity_mw: 42,
      first_year: 2021,
      estimate: false,
      source: "EIA-860M Oct 2026",
    };
    const withEnergy = {
      ...v,
      rounds: {
        ...v.rounds,
        [round.round_id]: { ...round, results: [{ ...first, energy }, ...round.results.slice(1)] },
      },
    };
    const lines = toRoundCSV(withEnergy).trimEnd().split("\n");
    expect(lines[0]).toBe([...EXPORT_COLUMNS, ...ENERGY_COLUMNS].join(","));
    const row = exportRows(withEnergy).find((r) => r.ref === first.place_id)!;
    expect(row.capacity_mw).toBe(42);
    expect(row.first_year).toBe(2021);
    expect(row.capacity_estimate).toBe(false);
  });

  it("writes JSON with the round and the scope", () => {
    const j = toRoundJSON(view(golf));
    expect(j).toMatchObject({ round: 2, type: "refine", year: 2025, scope: "Massachusetts" });
    expect(j.results).toHaveLength(100);
    expect(exportName(view(golf))).toMatch(/^earthgrep-[a-z0-9-]+-round-2$/);
  });

  it("is empty before any round", () => {
    const v = foldTurn([]);
    expect(exportRows(v)).toEqual([]);
    expect(toRoundCSV(v)).toBe(EXPORT_COLUMNS.join(",") + "\n");
  });
});
