import { describe, expect, it } from "vitest";
import { ALL_WORDS, statusWords, TYPE_TOTAL_MS, typeStepMs } from "./statusWords";

/** A small seeded generator, so the draws repeat. */
function seeded(seed = 1) {
  let s = seed;
  return () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
}

describe("status words", () => {
  it("has the 165 phrases of the tab in one pool", () => {
    expect(ALL_WORDS).toHaveLength(165);
    expect(new Set(ALL_WORDS).size).toBe(165);
  });

  it("draws every phrase once before repeating", () => {
    const next = statusWords(seeded(7));
    const first = Array.from({ length: ALL_WORDS.length }, () => next());
    expect(new Set(first).size).toBe(ALL_WORDS.length);
    expect(first.at(-1)).not.toBe(next()); // the refill does not start with the last phrase
  });

  it("types every phrase in under a second", () => {
    for (const w of ALL_WORDS) {
      expect(typeStepMs(w) * w.length).toBeLessThanOrEqual(TYPE_TOTAL_MS + 1e-6);
      expect(typeStepMs(w)).toBeLessThanOrEqual(30);
    }
    expect(typeStepMs("Mapping")).toBe(30);
  });
});
