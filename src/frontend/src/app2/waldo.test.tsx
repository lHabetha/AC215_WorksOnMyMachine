// The "find Waldo" easter egg: the globe's spin, where he turns up, and the chat's button under the egg's answer.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import waldo from "../mocks/fixtures/v2/waldo.json";
import { pickFixture } from "../mocks/v2";
import { foldTurn, type JobEvent } from "./turn";
import { approachTiles, easeInOut, flightMs, pickSpin, pickSpot, spiral, SPOTS, waldoPx, zoomStart } from "./waldo";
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

  it("spins 2-6 turns in 4-8 s", () => {
    for (const r of [0, 0.5, 0.999]) {
      const { ms, turns } = pickSpin(() => r);
      expect(ms).toBeGreaterThanOrEqual(4000);
      expect(ms).toBeLessThan(8000);
      expect(turns).toBeGreaterThanOrEqual(2);
      expect(turns).toBeLessThan(6);
    }
    expect(easeInOut(0)).toBe(0);
    expect(easeInOut(0.5)).toBeCloseTo(0.5);
    expect(easeInOut(1)).toBe(1);
  });

  it("spirals in: zooms while about half a turn is left, then lands slowly on the spot", () => {
    const paris: [number, number] = [2.298, 48.856];
    for (const spin of [
      { ms: 4000, turns: 2 },
      { ms: 6000, turns: 3.5 },
      { ms: 7900, turns: 5.9 },
    ]) {
      const zoomAt = zoomStart(spin.turns) * spin.ms;
      expect(spiral(paris, spin, zoomAt * 0.99).zoom).toBeCloseTo(1.6); // the whole globe while it spins
      // The turning still left once the zoom starts: 0.6 turns (Linus: "maybe half a rotation").
      expect(spin.turns * (1 - easeInOut(zoomStart(spin.turns)))).toBeCloseTo(0.6, 1);
      // It really spins first (Linus 5 Nov: in #251 it stood still until the zoom): the turns before the zoom-in.
      let turned = 0;
      for (let t = 10, last = spiral(paris, spin, 0).lon; t <= zoomAt; t += 10) {
        const lon = spiral(paris, spin, t).lon;
        turned += (((last - lon) % 360) + 360) % 360; // westward: the longitude in view goes down
        last = lon;
      }
      expect(turned / 360).toBeCloseTo(spin.turns - 0.6, 0);
      const total = flightMs(spin);
      const end = spiral(paris, spin, total);
      expect(end.lon).toBeCloseTo(paris[0]);
      expect(end.lat).toBeCloseTo(paris[1]);
      expect(end.zoom).toBeCloseTo(17);
      // The last 3 zoom levels take at least 3 s (Linus: the end was too fast).
      let t14 = 0;
      for (let t = 0; t <= total; t += 10) if (spiral(paris, spin, t).zoom < 14) t14 = t;
      expect(total - t14).toBeGreaterThan(3000);
      let zoom = 0;
      for (let t = 0; t <= total; t += 50) {
        const c = spiral(paris, spin, t);
        expect(c.zoom).toBeGreaterThanOrEqual(zoom - 1e-9); // only ever closer
        zoom = c.zoom;
      }
    }
  });

  it("stays near him while it zooms, so the imagery on the way in can be fetched ahead", () => {
    const paris: [number, number] = [2.298, 48.856];
    const spin = { ms: 6000, turns: 4 };
    const tiles = approachTiles(paris, spin, 1400, 860);
    expect(tiles.length).toBeLessThan(700); // about one screen of tiles per zoom level
    // The landing view's own tile at the level MapLibre draws zoom 17 with (18).
    const n = 2 ** 18;
    const x = Math.floor(((paris[0] + 180) / 360) * n);
    const r = (paris[1] * Math.PI) / 180;
    const y = Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n);
    expect(tiles).toContain(`18/${y}/${x}`);
    // Close in, the camera is never more than half a screen from him.
    for (let t = 0; t <= flightMs(spin); t += 25) {
      const c = spiral(paris, spin, t);
      if (c.zoom < 8) continue;
      const screenDeg = (1400 / (512 * 2 ** c.zoom)) * 360;
      expect(Math.abs(c.lon - paris[0])).toBeLessThan(screenDeg / 2);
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
