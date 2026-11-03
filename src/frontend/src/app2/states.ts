// The border the map draws around a one-state search: the state's outline from public/us-states.json (scripts/us_states.py,
// Census 2024 cartographic boundaries at about 400 m), sharper than the scope's own polygon (region_outlines, about
// 3 km). Every other area (several regions, a drawn polygon, outside the US) keeps the scope's polygon. Fetched once,
// the first time a search area is drawn; until it is in (or if it fails) the scope's polygon is drawn.
import { useEffect, useState } from "react";
import type { Geometry } from "geojson";
import type { components } from "../api/schema";
import { searchArea } from "./turn";

type Scope = components["schemas"]["Scope"];
export type StateOutlines = ReadonlyMap<string, Geometry>; // region id ("US-MA") -> outline

let loading: Promise<StateOutlines> | null = null;
const load = () =>
  (loading ??= fetch("/us-states.json")
    .then((r) => {
      if (!r.ok) throw new Error(`us-states.json: HTTP ${r.status}`);
      return r.json() as Promise<{ features: { id: string; geometry: Geometry }[] }>;
    })
    .then((fc) => new Map(fc.features.map((f) => [f.id, f.geometry])))
    .catch((e: unknown) => {
      loading = null; // try again next time
      throw e;
    }));

/** The state outlines once they are in, else null. */
export function useStateOutlines(): StateOutlines | null {
  const [states, setStates] = useState<StateOutlines | null>(null);
  useEffect(() => {
    let live = true;
    load().then(
      (s) => live && setStates(s),
      () => {}, // no file: the scope's polygon stays
    );
    return () => {
      live = false;
    };
  }, []);
  return states;
}

/** The area a search scans, as drawn: a single US state's own outline, else the scope's polygon. */
export function areaOf(scope: Scope | null | undefined, states: StateOutlines | null) {
  const only = scope?.kind === "regions" && scope.regions?.length === 1 ? scope.regions[0] : undefined;
  const outline = only ? states?.get(only) : undefined;
  return (outline ?? searchArea(scope)) as { type: string; coordinates: unknown } | null;
}
