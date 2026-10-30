import { describe, expect, it } from "vitest";
import { GENERAL_WORDS, PHASE_WORDS, phaseOfTool, statusWords } from "./statusWords";

/** A small seeded generator, so the draws repeat. */
function seeded(seed = 1) {
  let s = seed;
  return () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
}

describe("status words", () => {
  it("has the 165 phrases of the tab", () => {
    const all = [...GENERAL_WORDS, ...Object.values(PHASE_WORDS).flat()];
    expect(all).toHaveLength(165);
    expect(new Set(all).size).toBe(165);
  });

  it("draws every general word once before repeating, with an ellipsis", () => {
    const next = statusWords(seeded(7));
    const first = Array.from({ length: GENERAL_WORDS.length }, () => next());
    expect(first.every((w) => w.endsWith("…"))).toBe(true);
    expect(new Set(first).size).toBe(GENERAL_WORDS.length);
    expect(first.at(-1)).not.toBe(next()); // the refill does not start with the last word
  });

  it("takes about half from the running phase", () => {
    const next = statusWords(seeded(3));
    const draws = Array.from({ length: 200 }, () => next("check").slice(0, -1));
    const fromPhase = draws.filter((w) => (PHASE_WORDS.check as readonly string[]).includes(w)).length;
    expect(fromPhase).toBeGreaterThan(70);
    expect(fromPhase).toBeLessThan(130);
  });

  it("maps tools to phases", () => {
    expect(phaseOfTool("check")).toBe("check");
    expect(phaseOfTool("set_scope")).toBeNull();
    expect(phaseOfTool(undefined)).toBeNull();
  });
});
