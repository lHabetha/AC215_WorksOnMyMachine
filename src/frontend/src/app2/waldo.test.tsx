// The "find Waldo" easter egg: the globe's spin, where he turns up, and the chat's button under the egg's answer.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import waldo from "../mocks/fixtures/v2/waldo.json";
import { pickFixture } from "../mocks/v2";
import { foldTurn, type JobEvent } from "./turn";
import { easeInOut, pickSpin, pickSpot, spinLon, spiral, SPOTS, waldoPx, zoomStart } from "./waldo";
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

  it("spins 2-6 turns in 4-8 s and ends over the spot", () => {
    for (const r of [0, 0.5, 0.999]) {
      const { ms, turns } = pickSpin(() => r);
      expect(ms).toBeGreaterThanOrEqual(4000);
      expect(ms).toBeLessThan(8000);
      expect(turns).toBeGreaterThanOrEqual(2);
      expect(turns).toBeLessThan(6);
    }
    expect(spinLon(-71.1, 3.25, 1)).toBeCloseTo(-71.1);
    expect(spinLon(-71.1, 3, 0)).toBeCloseTo(-71.1); // whole turns start over the same place
    for (let t = 0; t <= 1; t += 0.05) {
      const lon = spinLon(151.2, 4.7, t);
      expect(lon).toBeGreaterThanOrEqual(-180);
      expect(lon).toBeLessThan(180);
    }
    expect(easeInOut(0)).toBe(0);
    expect(easeInOut(0.5)).toBeCloseTo(0.5);
    expect(easeInOut(1)).toBe(1);
  });

  it("spirals in: zooms while about half a turn is left, lands on the spot", () => {
    const paris: [number, number] = [2.298, 48.856];
    for (const turns of [2, 3.5, 6]) {
      const z0 = zoomStart(turns);
      const before = spiral(paris, turns, z0 * 0.99);
      expect(before.zoom).toBeCloseTo(1.6); // the whole globe while it spins
      // The turning still left once the zoom starts: 0.6 turns (Linus: "maybe half a rotation").
      const p = z0 / 0.92;
      expect(turns * (1 - easeInOut(p))).toBeCloseTo(0.6, 1);
      const end = spiral(paris, turns, 1);
      expect(end.lon).toBeCloseTo(paris[0]);
      expect(end.lat).toBeCloseTo(paris[1]);
      expect(end.zoom).toBeCloseTo(17);
      let zoom = 0;
      for (let t = 0; t <= 1; t += 0.02) {
        const c = spiral(paris, turns, t);
        expect(c.zoom).toBeGreaterThanOrEqual(zoom - 1e-9); // only ever closer
        zoom = c.zoom;
      }
    }
  });

  it("is as big as the map's scale makes him", () => {
    expect(waldoPx(17)).toBe(120);
    expect(waldoPx(16)).toBe(60);
    expect(waldoPx(6)).toBeLessThan(0.1); // invisible over a whole country
    expect(waldoPx(19)).toBe(300); // capped close up
  });

  it("shows its button only under the egg's answer", () => {
    expect(egg(waldo)).toContain("Find him again");
    expect(egg(golf)).toBe("");
  });

  it("the mock answers waldo messages with the egg", () => {
    expect(pickFixture("Find Waldo!", false)).toBe("waldo");
    expect(pickFixture("golf courses in MA", false)).toBe("golf");
  });
});
