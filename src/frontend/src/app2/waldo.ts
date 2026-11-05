// The "find Waldo" easter egg (Linus 5 Nov 2026). The agent answers such a message itself, without searching, and
// marks its final message easter_egg: "waldo" (agents v2/easter_eggs.py). Here and in WaldoEgg.tsx: a little hiker
// in a green bobble hat (our own drawing, not the book character) hides near a busy landmark; the map flies there and
// the user clicks the hiker to find them. All of the egg is in these two files and waldo.css; it never touches the
// search. A hide clears the map of earlier results (they come back with "Show on the map"); results shown again take
// the hiker away.
import { useContext, useEffect, useRef, useSyncExternalStore } from "react";
import { Marker, type MapLibreMap } from "maplibre-gl";
import { MapPadding } from "./mapPadding";
import { getApp2, setApp2, useApp2 } from "./store";
import "./waldo.css";

export const WALDO = "waldo";

/** Busy places the hiker hides near, [lon, lat] of a spot in the middle of each. Recalled from memory [verify]; a few
 * hundred metres off only changes the scenery. */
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

const ZOOM = 17; // about 1.5 km across a laptop window
const HINT_ZOOM = 18.5;
const FLY_MS = 2500;

export const WORDS = {
  again: "Hide them again",
  hint: "Give me a hint",
  start: "Start looking",
  looking: "Somewhere on the map…",
  hiker: "The hidden hiker",
  found: (s: number) => `Found in ${s} s!`,
  foundChat: (s: number, place: string) => `You found the hiker near ${place} in ${s} s.`,
};

// ---- the egg's own state (outside the app's store, so nothing else depends on it) ----

export interface WaldoState {
  hides: number; // bumped: hide the hiker somewhere new
  hints: number; // bumped: fly in close and make the hiker wave
  spot: number | null; // index into SPOTS
  hiddenAt: number | null; // ms, when the map arrived
  foundS: number | null; // seconds it took
}

let state: WaldoState = { hides: 0, hints: 0, spot: null, hiddenAt: null, foundS: null };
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

/** Where the hiker stands: 60-160 m from the spot in a random direction, so not in the middle of the view. */
export function hideAt(at: [number, number], rnd: () => number = Math.random): [number, number] {
  const m = 60 + rnd() * 100;
  const a = rnd() * 2 * Math.PI;
  const dLat = (m * Math.sin(a)) / 111_320;
  const dLon = (m * Math.cos(a)) / (111_320 * Math.cos((at[1] * Math.PI) / 180));
  return [at[0] + dLon, at[1] + dLat];
}

export const hide = () => set({ hides: state.hides + 1, spot: pickSpot(state.spot), hiddenAt: null, foundS: null });
export const hint = () => set({ hints: state.hints + 1 });

// ---- on the map ----

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/** The hiker: our own drawing (a bobble hat in Earthgrep green and white, a navy coat, a backpack). */
const HIKER = `<svg viewBox="0 0 24 36" width="18" height="27" aria-hidden="true">
  <circle cx="12" cy="2.6" r="2.2" fill="#fff"/>
  <path d="M6 10 Q6 3.5 12 3.5 Q18 3.5 18 10 Z" fill="#34f56d"/>
  <rect x="6.6" y="5.6" width="10.8" height="1.6" fill="#fff"/>
  <rect x="6" y="8.4" width="12" height="1.6" fill="#fff"/>
  <circle cx="12" cy="13" r="3.6" fill="#f1c9a5"/>
  <rect x="15.5" y="16.5" width="4" height="8" rx="1.5" fill="#c97b2e"/>
  <path d="M7 17 Q12 15.8 17 17 L17.5 26 L6.5 26 Z" fill="#26323d"/>
  <rect x="7.5" y="26" width="3.4" height="7.5" fill="#3d4a55"/>
  <rect x="13.1" y="26" width="3.4" height="7.5" fill="#3d4a55"/>
  <rect x="6.8" y="33" width="4.4" height="2.4" rx="1" fill="#1b1f23"/>
  <rect x="12.8" y="33" width="4.4" height="2.4" rx="1" fill="#1b1f23"/>
</svg>`;

/** MapPane's part: on each hide, fly to a new spot and put the hiker there; a click on them is a find. */
export function useWaldoOnMap(map: MapLibreMap | null) {
  const padding = useContext(MapPadding);
  const { hides, hints, spot } = useWaldo();
  const marker = useRef<Marker | null>(null);
  const point = useRef<[number, number] | null>(null);
  const left = useRef<unknown>(null); // the view a hide took off the map: only another one ends the game

  useEffect(() => {
    if (!map || !hides || spot === null) return;
    const where = SPOTS[spot]!.at;
    const at = hideAt(where);
    point.current = at;
    const el = document.createElement("button");
    el.type = "button";
    el.className = "waldo-hiker";
    el.setAttribute("aria-label", WORDS.hiker);
    el.innerHTML = HIKER;
    el.addEventListener("click", (e) => {
      e.stopPropagation(); // not a click on the map (it would let go of a picked place)
      const { hiddenAt, foundS } = getWaldo();
      if (foundS !== null) return;
      const s = Math.max(1, Math.round((Date.now() - (hiddenAt ?? Date.now())) / 1000));
      set({ foundS: s });
      el.classList.remove("hint");
      el.classList.add("found");
      const bubble = document.createElement("span");
      bubble.className = "waldo-bubble";
      bubble.textContent = WORDS.found(s);
      el.appendChild(bubble);
    });
    left.current = getApp2().view;
    setApp2({ view: null }); // no earlier search's dots or dimmed outside over the hiding place
    marker.current?.remove();
    marker.current = new Marker({ element: el, anchor: "bottom" }).setLngLat(at).addTo(map);
    const duration = reduced() ? 0 : FLY_MS;
    map.flyTo({ center: where, zoom: ZOOM, padding, duration, essential: true });
    // The clock starts once the map has arrived (moveend also comes when the user breaks off the flight).
    const arrived = () => set({ hiddenAt: Date.now() });
    map.once("moveend", arrived);
    return () => {
      map.off("moveend", arrived);
    };
    // Only on a new hide (not when the cards move the padding).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, hides]);

  useEffect(() => {
    const el = marker.current?.getElement();
    if (!map || !hints || !el || !point.current || getWaldo().foundS !== null) return;
    el.classList.add("hint");
    map.flyTo({ center: point.current, zoom: HINT_ZOOM, padding, duration: reduced() ? 0 : 1200, essential: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, hints]);

  // Results on the map again (a new answer, "Show on the map"): the game is over.
  const view = useApp2((s) => s.view);
  useEffect(() => {
    if (view === null || view === left.current || !marker.current) return;
    marker.current.remove();
    marker.current = null;
    set({ spot: null, hiddenAt: null, foundS: null });
  }, [view]);

  // The map going away takes the hiker with it.
  useEffect(
    () => () => {
      marker.current?.remove();
      marker.current = null;
    },
    [map],
  );
}
