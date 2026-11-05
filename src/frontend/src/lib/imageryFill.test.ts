import { describe, expect, it, vi } from "vitest";
import { findTile, isPlaceholder, MAX_UP } from "./imageryFill";

vi.mock("maplibre-gl", () => ({ addProtocol: vi.fn() }));

const bytes = (n: number, fill = 1) => new Uint8Array(n).fill(fill).buffer;
const GREY = bytes(10, 0); // stands in for the placeholder
const isGrey = async (b: ArrayBuffer) => b.byteLength === 10;

describe("findTile", () => {
  it("takes the tile itself when it has imagery", async () => {
    const get = vi.fn(async () => bytes(5000));
    expect(await findTile(17, 100, 200, get, isGrey)).toMatchObject({ up: 0 });
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("walks up to the nearest coarser tile with imagery, asking for the parent that covers it", async () => {
    const get = vi.fn(async (z: number) => (z > 15 ? GREY : bytes(5000)));
    const f = await findTile(19, 1003, 2007, get, isGrey);
    expect(f?.up).toBe(4);
    expect(get.mock.calls.map((c) => c.slice(0, 3))).toEqual([
      [19, 1003, 2007],
      [18, 501, 1003],
      [17, 250, 501],
      [16, 125, 250],
      [15, 62, 125],
    ]);
    // A neighbour under the same parents skips the levels known to be empty.
    get.mockClear();
    expect((await findTile(18, 501, 1003, get, isGrey))?.up).toBe(3);
    expect(get.mock.calls.map((c) => c[0])).toEqual([15]);
  });

  it("treats a missing tile (a Wayback 404) like a placeholder, keeping each tile set's empty tiles apart", async () => {
    const get = vi.fn(async (z: number) => (z > 14 ? null : bytes(5000)));
    expect((await findTile(16, 40, 80, get, isGrey, "wb7:"))?.up).toBe(2);
    get.mockClear();
    expect((await findTile(16, 40, 80, get, isGrey, "wb8:"))?.up).toBe(2);
    expect(get).toHaveBeenCalledTimes(3); // another release asks again
  });

  it("gives up after MAX_UP levels", async () => {
    const get = vi.fn(async () => GREY);
    expect(await findTile(19, 7, 7, get, isGrey)).toBeNull();
    expect(get.mock.calls.length).toBeLessThanOrEqual(MAX_UP + 1);
  });
});

describe("isPlaceholder", () => {
  it("is not fooled by an ordinary tile of the placeholder's size, nor by a big tile", async () => {
    expect(await isPlaceholder(bytes(2521), async () => false)).toBe(false);
    expect(await isPlaceholder(bytes(20000), async () => true)).toBe(false); // big tiles are never decoded
    expect(await isPlaceholder(bytes(3000), async () => true)).toBe(true); // a small flat grey tile is
  });
});
