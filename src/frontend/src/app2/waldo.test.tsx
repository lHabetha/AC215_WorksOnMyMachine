// The "find Waldo" easter egg: where the hiker hides, and the chat's buttons under the egg's answer.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import waldo from "../mocks/fixtures/v2/waldo.json";
import { pickFixture } from "../mocks/v2";
import { foldTurn, type JobEvent } from "./turn";
import { hideAt, pickSpot, SPOTS } from "./waldo";
import WaldoEgg from "./WaldoEgg";

const egg = (job: { events: unknown[] }) => {
  const events = job.events as JobEvent[];
  return renderToStaticMarkup(<WaldoEgg view={foldTurn(events)} events={events} />);
};

describe("waldo easter egg", () => {
  it("never hides in the same spot twice in a row", () => {
    for (let last = 0; last < SPOTS.length; last++)
      for (const r of [0, 0.3, 0.5, 0.99]) {
        const i = pickSpot(last, () => r);
        expect(i).not.toBe(last);
        expect(i).toBeGreaterThanOrEqual(0);
        expect(i).toBeLessThan(SPOTS.length);
      }
    expect(pickSpot(null, () => 0.99)).toBe(SPOTS.length - 1);
  });

  it("hides 60-160 m from the spot", () => {
    const at: [number, number] = [-71.1167, 42.3745];
    for (const r of [0, 0.25, 0.5, 0.75, 0.999]) {
      const [lon, lat] = hideAt(at, () => r);
      const dx = (lon - at[0]) * 111_320 * Math.cos((at[1] * Math.PI) / 180);
      const dy = (lat - at[1]) * 111_320;
      const m = Math.hypot(dx, dy);
      expect(m).toBeGreaterThanOrEqual(59.9);
      expect(m).toBeLessThanOrEqual(160.1);
    }
  });

  it("shows its buttons only under the egg's answer", () => {
    expect(egg(waldo)).toContain("Start looking");
    expect(egg(golf)).toBe("");
  });

  it("the mock answers waldo messages with the egg", () => {
    expect(pickFixture("Find Waldo!", false)).toBe("waldo");
    expect(pickFixture("golf courses in MA", false)).toBe("golf");
  });
});
