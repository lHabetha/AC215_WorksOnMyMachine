// Esri World Imagery answers every tile it has no picture for with the same grey "Map data not yet available" JPEG
// (where only coarse imagery exists: deserts, much of Africa, oceans, past zoom ~15-17). Both maps load the basemap
// through the "esri-fill://" protocol instead: a placeholder tile is replaced by the nearest coarser tile that has
// imagery, cropped to the same area and enlarged (blurred, never grey). An older year's Esri Wayback release (the year
// slider, wayback.ts) loads through "esri-fill://wb<release>/..." the same way; Wayback answers 404 where a release has
// no tile at that zoom, which is filled the same way.
import { addProtocol } from "maplibre-gl";
import { IMAGERY_TILES } from "./imagery";
import { waybackTileUrl } from "./wayback";

export const IMAGERY_FILL_TILES = "esri-fill://{z}/{y}/{x}";
/** A Wayback release's tiles through the fill (the release must be loaded: wayback.ts loadReleases). */
export const waybackFillTiles = (release: number) => `esri-fill://wb${release}/{z}/{y}/{x}`;

/** The placeholder, byte for byte (the same 2,521-byte JPEG at every zoom and place, checked 30 Oct 2026). */
const PLACEHOLDER_BYTES = 2521;
const PLACEHOLDER_SHA256 = "9eafd300d61393184a4abc1d458564cfd1cd9b6f9c4e9c74687045c0a0e5b858";
const PLACEHOLDER_GREY = 204;
/** How many levels up a placeholder looks for imagery (z19 down to z11). */
export const MAX_UP = 8;

const hex = (b: ArrayBuffer) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, "0")).join("");

/** The placeholder by its bytes; a small tile that is not is decoded and checked for the flat grey of a changed
 * placeholder (border pixels all the same neutral grey). */
export async function isPlaceholder(buf: ArrayBuffer, decode = flatGrey): Promise<boolean> {
  if (buf.byteLength === PLACEHOLDER_BYTES && hex(await crypto.subtle.digest("SHA-256", buf)) === PLACEHOLDER_SHA256)
    return true;
  return buf.byteLength < 4096 && (await decode(buf));
}

async function flatGrey(buf: ArrayBuffer): Promise<boolean> {
  if (typeof OffscreenCanvas === "undefined") return false;
  const bmp = await createImageBitmap(new Blob([buf]));
  const c = new OffscreenCanvas(bmp.width, bmp.height).getContext("2d")!;
  c.drawImage(bmp, 0, 0);
  const w = bmp.width - 1;
  const h = bmp.height - 1;
  const spots = [
    [0, 0],
    [w, 0],
    [0, h],
    [w, h],
    [w >> 1, 0],
    [w >> 1, h],
    [0, h >> 1],
    [w, h >> 1],
  ];
  return spots.every(([x, y]) => {
    const [r, g, b] = c.getImageData(x!, y!, 1, 1).data;
    return Math.abs(r! - PLACEHOLDER_GREY) <= 3 && Math.abs(g! - r!) <= 2 && Math.abs(b! - r!) <= 2;
  });
}

export interface Found {
  up: number; // levels above the asked tile (0: the tile itself)
  buf: ArrayBuffer;
}

/** The asked tile, or the nearest coarser one with imagery; null when there is none within MAX_UP levels. `get`
 * answers null for a tile that does not exist (404). `ns` keeps each tile set's known-empty tiles apart. */
export async function findTile(
  z: number,
  y: number,
  x: number,
  get: (z: number, y: number, x: number) => Promise<ArrayBuffer | null>,
  placeholder: (buf: ArrayBuffer) => Promise<boolean> = isPlaceholder,
  ns = "",
): Promise<Found | null> {
  for (let up = 0; up <= Math.min(MAX_UP, z); up++) {
    const k = 2 ** up;
    const key = `${ns}${z - up}/${Math.floor(y / k)}/${Math.floor(x / k)}`;
    if (EMPTY.has(key)) continue;
    const buf = await get(z - up, Math.floor(y / k), Math.floor(x / k));
    if (buf && !(await placeholder(buf))) return { up, buf };
    remember(key);
  }
  return null;
}

// Tiles known to be placeholders, so neighbours go straight to the coarser level (bounded).
const EMPTY = new Set<string>();
const remember = (key: string) => {
  if (EMPTY.size > 4096) EMPTY.clear();
  EMPTY.add(key);
};

const url = (z: number, y: number, x: number) =>
  IMAGERY_TILES.replace("{z}", String(z)).replace("{y}", String(y)).replace("{x}", String(x));

async function loadTile(z: number, y: number, x: number, signal: AbortSignal, release: number | null = null) {
  const get = async (zz: number, yy: number, xx: number) => {
    const u = release === null ? url(zz, yy, xx) : waybackTileUrl(release, zz, yy, xx);
    if (!u) throw new Error(`Wayback release ${release} is not loaded`);
    const r = await fetch(u, { signal });
    if (release !== null && r.status === 404) return null; // Wayback: no tile at this zoom
    if (!r.ok) throw new Error(`Imagery tile ${zz}/${yy}/${xx}: ${r.status}`);
    return r.arrayBuffer();
  };
  const found = await findTile(z, y, x, get, isPlaceholder, release === null ? "" : `wb${release}:`);
  if (!found) return { data: await createImageBitmap(new OffscreenCanvas(1, 1)) }; // nothing anywhere: see-through
  if (!found.up) return { data: found.buf };
  // The part of the coarser tile that covers the asked one, enlarged to a whole tile.
  const k = 2 ** found.up;
  const part = 256 / k;
  const bmp = await createImageBitmap(new Blob([found.buf]));
  const data = await createImageBitmap(bmp, (x % k) * part, (y % k) * part, part, part, {
    resizeWidth: 256,
    resizeHeight: 256,
    resizeQuality: "high",
  });
  return { data };
}

let registered = false;
/** Registers esri-fill:// once (both maps call it). */
export function registerImageryFill() {
  if (registered) return;
  registered = true;
  addProtocol("esri-fill", async (params, abort) => {
    const m = /^esri-fill:\/\/(?:wb(\d+)\/)?(\d+)\/(\d+)\/(\d+)/.exec(params.url);
    if (!m) throw new Error(`Bad imagery tile ${params.url}`);
    const release = m[1] === undefined ? null : Number(m[1]);
    return loadTile(Number(m[2]), Number(m[3]), Number(m[4]), abort.signal, release);
  });
}
