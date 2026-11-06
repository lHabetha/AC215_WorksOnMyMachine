// The "find Waldo" easter egg (Linus 5 Nov 2026). The agent answers such a message itself, without searching, and
// marks its final message easter_egg: "waldo" (agents v2/easter_eggs.py). Here and in WaldoEgg.tsx: the globe zooms
// out and spins fast around its axis (2-6 turns in 4-8 s); while it slows down it already zooms in, a spiral that
// still turns about half a rotation, and lands on a random landmark where Waldo dances (Linus's own animation, 150
// frames at 25 fps, made 260 px tall for the map, 1.7 MB: waldo-dance.webp). He keeps his real size on the map, so
// he only shows in the last second of the zoom. The dance loads first, then the imagery along the way in (the
// browser keeps Esri tiles a day), so neither the dance nor the last seconds of the map lag. All of the egg is in
// these files and waldo.css; it never touches the search. Finding him clears the map of earlier results (they come
// back with "Show on the map"); results shown again take him away.
import { useContext, useEffect, useRef, useSyncExternalStore } from "react";
import { Marker, type MapLibreMap } from "maplibre-gl";
import { IMAGERY_TILES } from "../lib/imagery";
import { IMAGERY_FILL_TILES } from "../lib/imageryFill";
import { MapPadding } from "./mapPadding";
import { getApp2, setApp2, useApp2 } from "./store";
import waldoDance from "./waldo-dance.webp";
import "./waldo.css";

export const WALDO = "waldo";

/** Places Waldo turns up at, [lon, lat] of a spot in the middle of each. Recalled from memory [verify]; a few hundred
 * metres off only changes the scenery. */
export const SPOTS: { name: string; at: [number, number] }[] = [
  { name: "Harvard Yard", at: [-71.1167, 42.3745] },
  { name: "Central Park", at: [-73.9665, 40.7812] },
  { name: "Copacabana", at: [-43.1822, -22.9711] },
  { name: "Shibuya", at: [139.7006, 35.6595] },
  { name: "Champ de Mars", at: [2.298, 48.856] },
  { name: "Giza", at: [31.1342, 29.9792] },
  { name: "Santa Monica Pier", at: [-118.4973, 34.0094] },
  { name: "Piazza San Marco", at: [12.3388, 45.4341] },
  { name: "Sydney Opera House", at: [151.2153, -33.8568] },
  { name: "Grand Canyon", at: [-112.1086, 36.0617] },
];

const GLOBE_ZOOM = 1.6; // the whole Earth in view while it spins
const ZOOM = 17; // about 1.5 km across a laptop window
const OUT_MS = 900; // zooming out before the spin
const ZOOM_MS = 7000; // the zoom-in, from the globe to street level; it starts while the spin is slowing down
const LEFT_TURNS = 0.6; // the globe still turns this much once the zoom-in starts (Linus: "maybe half a rotation")
// His height at ZOOM (the dance frames have a little room around him); at other zooms he scales with the map (half
// the size per zoom level out).
const WALDO_PX = 130;

export const WORDS = {
  again: "Find him again",
  waldo: "Waldo",
  found: "Found him!",
  foundAt: (place: string) => `Found him near ${place}.`,
};

// ---- the egg's own state (outside the app's store, so nothing else depends on it) ----

export interface WaldoState {
  hides: number; // bumped: spin the globe and find him somewhere new
  spot: number | null; // index into SPOTS
  arrived: boolean; // the map has landed on him
}

let state: WaldoState = { hides: 0, spot: null, arrived: false };
const listeners = new Set<() => void>();
const set = (p: Partial<WaldoState>) => {
  state = { ...state, ...p };
  for (const l of listeners) l();
};
const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};
export const getWaldo = () => state;
export const useWaldo = () => useSyncExternalStore(subscribe, getWaldo, getWaldo);

/** Another spot than the last one. */
export function pickSpot(last: number | null, rnd: () => number = Math.random): number {
  const n = SPOTS.length;
  const i = Math.floor(rnd() * (last === null ? n : n - 1));
  return last !== null && i >= last ? i + 1 : i;
}

/** The spin: how long (4-8 s) and how many turns (2-6), picked at random. */
export function pickSpin(rnd: () => number = Math.random): Spin {
  return { ms: 4000 + rnd() * 4000, turns: 2 + rnd() * 4 };
}

/** Slow start, fast middle, slow stop. */
export const easeInOut = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

/** The zoom-in's pace: quick through the far levels, then a long slow approach (the last 3 zoom levels take half of
 * it, the last one about a third), so the last seconds show the city coming close instead of a rush. */
export const zoomEase = (s: number) => 1 - (1 - s ** 1.5) ** 4;

/** When the zoom-in starts, as a share (0-1) of the spin: once only LEFT_TURNS turns are left. */
export function zoomStart(turns: number): number {
  const left = Math.min(0.5, LEFT_TURNS / turns); // the share of the turning still to come: (2 - 2p)^3 / 2 = left
  return 1 - Math.cbrt(2 * left) / 2;
}

export interface Camera {
  lon: number;
  lat: number;
  zoom: number;
}

export interface Spin {
  ms: number; // how long the globe turns
  turns: number;
}

/** How long the whole flight takes: the spin up to the zoom-in, then the zoom-in. */
export const flightMs = (spin: Spin) => zoomStart(spin.turns) * spin.ms + ZOOM_MS;

/** The camera `ms` into the flight: spinning out at the whole globe, then spiralling in to `at`. While it zooms, the
 * distance left to him shrinks with the view (2^-zoom), so he stays within about half a screen and the map never
 * sweeps across a country at street level (that is what left the last seconds black, Linus 5 Nov). */
export function spiral(at: [number, number], spin: Spin, ms: number): Camera {
  const zoomAt = zoomStart(spin.turns) * spin.ms;
  const s = Math.min(1, Math.max(0, (ms - zoomAt) / ZOOM_MS));
  const u = zoomEase(s); // 0-1 through the zoom-in
  const zoom = GLOBE_ZOOM + (ZOOM - GLOBE_ZOOM) * u;
  const near = 2 ** (GLOBE_ZOOM - zoom) * (1 - u); // 1 when the zoom starts, 0 on landing
  const spinLeft = (t: number) => 360 * spin.turns * (1 - easeInOut(Math.min(1, Math.max(0, t / spin.ms))));
  // Before the zoom: the spin alone. Then the spin, until the distance shrinking with the view is shorter.
  const lonLeft = ms < zoomAt ? spinLeft(ms) : Math.min(spinLeft(ms), spinLeft(zoomAt) * near);
  const lat0 = at[1] * 0.4; // the globe tilted a little towards him while it spins
  const lon = at[0] + lonLeft;
  return { lon: ((((lon + 180) % 360) + 360) % 360) - 180, lat: at[1] + (lat0 - at[1]) * near, zoom };
}

/** His height in pixels at a map zoom: true to the map's scale, capped close up. */
export const waldoPx = (zoom: number) => Math.min(WALDO_PX * 2.5, WALDO_PX * 2 ** (zoom - ZOOM));

// ---- the imagery on the way in, fetched ahead ----

const MAX_PREFETCH = 900;
const PREFETCH_AT_ONCE = 12;

const tileX = (lon: number, z: number) => ((lon + 180) / 360) * 2 ** z;
const tileY = (lat: number, z: number) => {
  const r = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
  return ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * 2 ** z;
};

/** The imagery tiles (z/y/x) the map will draw on the zoom-in, in the order it needs them: the camera path sampled,
 * at the level MapLibre picks for a 256 px source (one above the map's zoom), over a `w` x `h` px view. */
export function approachTiles(at: [number, number], spin: Spin, w: number, h: number, maxZ = 19): string[] {
  const out = new Set<string>();
  const zoomAt = zoomStart(spin.turns) * spin.ms;
  for (let i = 0; i <= 400 && out.size < MAX_PREFETCH; i++) {
    const c = spiral(at, spin, zoomAt + (ZOOM_MS * i) / 400);
    const z = Math.min(maxZ, Math.floor(c.zoom) + 1);
    if (z < 4) continue; // the whole globe: loaded while it spins
    const tilePx = 512 * 2 ** (c.zoom - z); // how wide one of these tiles is drawn
    const cx = tileX(c.lon, z);
    const cy = tileY(c.lat, z);
    const rx = w / 2 / tilePx + 0.5;
    const ry = h / 2 / tilePx + 0.5;
    const n = 2 ** z;
    for (let y = Math.max(0, Math.floor(cy - ry)); y <= Math.min(n - 1, Math.floor(cy + ry)); y++)
      for (let x = Math.floor(cx - rx); x <= Math.floor(cx + rx); x++) out.add(`${z}/${y}/${((x % n) + n) % n}`);
  }
  return [...out].slice(0, MAX_PREFETCH);
}

/** Fetch them a few at a time, so MapLibre later finds them in the browser's cache; stops when `stopped()`. */
async function prefetch(tiles: string[], stopped: () => boolean) {
  let next = 0;
  const worker = async () => {
    while (next < tiles.length && !stopped()) {
      const [z, y, x] = tiles[next++]!.split("/");
      const url = IMAGERY_TILES.replace("{z}", z!).replace("{y}", y!).replace("{x}", x!);
      await fetch(url)
        .then((r) => r.arrayBuffer())
        .catch(() => undefined);
    }
  };
  await Promise.all(Array.from({ length: PREFETCH_AT_ONCE }, worker));
}

/** Coarse copies of today's imagery under the map's own (max z3, z8 and z12, so their few tiles stay put while the zoom
 * races through the levels above): where a sharp tile is not in yet, these show blurred instead of black. */
const BASES = [
  { id: "waldo-base-12", maxzoom: 12 },
  { id: "waldo-base-8", maxzoom: 8 },
  { id: "waldo-base-3", maxzoom: 3 }, // the whole Earth in 64 tiles, loaded while it spins
];
function addBase(map: MapLibreMap) {
  let above = "imagery";
  for (const b of BASES) {
    if (!map.getLayer(above)) return;
    if (!map.getSource(b.id))
      map.addSource(b.id, { type: "raster", tiles: [IMAGERY_FILL_TILES], tileSize: 256, maxzoom: b.maxzoom });
    if (!map.getLayer(b.id)) map.addLayer({ id: b.id, type: "raster", source: b.id }, above);
    above = b.id;
  }
}
function removeBase(map: MapLibreMap) {
  for (const b of BASES) {
    if (map.getLayer(b.id)) map.removeLayer(b.id);
    if (map.getSource(b.id)) map.removeSource(b.id);
  }
}

export const findAgain = () => set({ hides: state.hides + 1, spot: pickSpot(state.spot), arrived: false });

// ---- on the map ----

/** The dance, downloaded and decoded once, before anything else the egg loads: an animated image still coming in
 * plays slowly until it is complete (Linus 5 Nov: slow motion for the first 5-10 s while the tiles took the line). */
let dance: Promise<void> | null = null;
export function loadDance(): Promise<void> {
  dance ??= new Promise((done) => {
    const img = new Image();
    img.setAttribute("fetchpriority", "high");
    img.src = waldoDance;
    img.decode().then(done, done); // a failed decode still lets the tiles go
  });
  return dance;
}
/** The tiles wait for the dance, at most this long. */
const DANCE_FIRST_MS = 6000;

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

function waldoElement(): HTMLElement {
  const el = document.createElement("div");
  el.className = "waldo-figure";
  const img = document.createElement("img");
  img.src = waldoDance;
  img.alt = WORDS.waldo;
  img.draggable = false;
  const bubble = document.createElement("span");
  bubble.className = "waldo-bubble";
  bubble.textContent = WORDS.found;
  el.append(bubble, img);
  return el;
}

/** MapPane's part: on each find, spin the globe, spiral in to a new spot where Waldo stands. */
export function useWaldoOnMap(map: MapLibreMap | null) {
  const padding = useContext(MapPadding);
  const { hides, spot } = useWaldo();
  const marker = useRef<Marker | null>(null);
  const left = useRef<unknown>(null); // the view a find took off the map: only another one ends the egg

  useEffect(() => {
    if (!map || !hides || spot === null) return;
    const where = SPOTS[spot]!.at;
    left.current = getApp2().view;
    setApp2({ view: null }); // no earlier search's dots or dimmed outside around him
    marker.current?.remove();
    void loadDance(); // first in line
    addBase(map);
    const el = waldoElement();
    marker.current = new Marker({ element: el, anchor: "bottom" }).setLngLat(where).addTo(map);
    // He is as big as the map's scale makes him, during the flight and after it (zooming out shrinks him again).
    const size = () => {
      const px = waldoPx(map.getZoom());
      el.style.setProperty("--waldo-h", `${px.toFixed(1)}px`);
      el.dataset.small = px < WALDO_PX * 0.6 ? "1" : "";
    };
    size();
    map.on("zoom", size);
    let frame = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const arrive = () => {
      el.dataset.arrived = "1";
      set({ arrived: true });
    };
    // A drag or a scroll during the flight hands the map back to the user (he is already there).
    const userTakesOver = () => {
      if (stopped) return;
      stopped = true;
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      arrive();
    };
    const box = map.getCanvasContainer();
    for (const ev of ["pointerdown", "wheel", "touchstart"]) box.addEventListener(ev, userTakesOver, { passive: true });
    if (reduced()) {
      map.jumpTo({ center: where, zoom: ZOOM, padding });
      arrive();
    } else {
      // Out to the whole globe, then one frame at a time: the spin, and while it slows down, the spiral in.
      const spin = pickSpin();
      const size0 = map.getContainer();
      const tiles = approachTiles(where, spin, size0.clientWidth, size0.clientHeight);
      const wait = new Promise((done) => setTimeout(done, DANCE_FIRST_MS));
      void Promise.race([loadDance(), wait]).then(() => prefetch(tiles, () => stopped));
      const start = spiral(where, spin, 0);
      map.easeTo({ center: [start.lon, start.lat], zoom: start.zoom, padding, duration: OUT_MS });
      timer = setTimeout(() => {
        const t0 = performance.now();
        const total = flightMs(spin);
        const step = (now: number) => {
          if (stopped) return;
          const t = Math.min(total, now - t0);
          const c = spiral(where, spin, t);
          map.jumpTo({ center: [c.lon, c.lat], zoom: c.zoom });
          if (t < total) frame = requestAnimationFrame(step);
          else {
            stopped = true;
            arrive();
          }
        };
        frame = requestAnimationFrame(step);
      }, OUT_MS);
    }
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      map.off("zoom", size);
      for (const ev of ["pointerdown", "wheel", "touchstart"]) box.removeEventListener(ev, userTakesOver);
    };
    // Only on a new find (not when the cards move the padding).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, hides]);

  // Results on the map again (a new answer, "Show on the map"): Waldo leaves.
  const view = useApp2((s) => s.view);
  useEffect(() => {
    if (view === null || view === left.current || !marker.current) return;
    marker.current.remove();
    marker.current = null;
    if (map) removeBase(map);
    set({ spot: null, arrived: false });
  }, [view, map]);

  // The map going away takes him with it.
  useEffect(
    () => () => {
      marker.current?.remove();
      marker.current = null;
    },
    [map],
  );
}
