import { describe, expect, it } from "vitest";
import { ALL_WORDS, ending, statusWords, TYPE_TOTAL_MS, typeStepMs } from "./statusWords";

/** A small seeded generator, so the draws repeat. */
function seeded(seed = 1) {
  let s = seed;
  return () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
}

describe("status words", () => {
  it("has exactly Linus's 80 phrases, verbatim", () => {
    expect(ALL_WORDS).toHaveLength(80);
    expect(new Set(ALL_WORDS).size).toBe(80);
    expect(ALL_WORDS).toContain("Wait, the earth is flat?!");
    expect(ALL_WORDS).toContain("Asking the internet, respectfully");
  });

  it("adds an ellipsis only where the phrase has no punctuation of its own", () => {
    expect(ending("Consulting the compass")).toBe("…");
    expect(ending("Wait, the earth is flat?!")).toBe("");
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
