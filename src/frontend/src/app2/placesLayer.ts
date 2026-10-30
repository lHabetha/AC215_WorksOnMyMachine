// /app2's map layers (P47): only the places the results sidebar lists, coloured by tier with probably-not faded, their
// outlines when zoomed in, and the search's scope outlined. A dot clicked picks the place (the sidebar scrolls to it);
// a place picked in the sidebar is flown to. A new round is fitted into view.
import { useEffect, useRef } from "react";
import type { FeatureCollection, Geometry } from "geojson";
import type { ExpressionSpecification, GeoJSONSource, MapLibreMap, PaddingOptions } from "maplibre-gl";
import { shownRound } from "./exportRound";
import { TIER_COLOR, usePicked } from "./results";
import { getApp2, setApp2, useApp2 } from "./store";
import type { Listed } from "./turn";

const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
const on = (key: string): ExpressionSpecification => ["boolean", ["feature-state", key], false];
const TIER_PAINT: ExpressionSpecification = [
  "match",
  ["get", "tier"],
  ...Object.entries(TIER_COLOR).flat(),
  TIER_COLOR.unchecked,
] as unknown as ExpressionSpecification;
const FADED: ExpressionSpecification = ["case", ["==", ["get", "tier"], "likely_no"], 0.4, 1];

/** Map features for the listed places: a point each, and the outline where the place has one. */
export function placeFeatures(places: readonly Listed[]) {
  const props = (p: Listed) => ({ id: p.place_id, tier: p.tier });
  const points: FeatureCollection = {
    type: "FeatureCollection",
    features: places.map((p) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [p.lon, p.lat] },
      properties: props(p),
    })),
  };
  const outlines: FeatureCollection = {
    type: "FeatureCollection",
    features: places.flatMap((p) =>
      p.geometry
        ? [{ type: "Feature" as const, geometry: p.geometry as unknown as Geometry, properties: props(p) }]
        : [],
    ),
  };
  return { points, outlines };
}

function addLayers(m: MapLibreMap) {
  m.addSource("scope", { type: "geojson", data: EMPTY });
  m.addSource("outlines", { type: "geojson", data: EMPTY, promoteId: "id" });
  m.addSource("places", { type: "geojson", data: EMPTY, promoteId: "id" });
  // The scope: a dark casing keeps the dashed line visible on bright imagery.
  m.addLayer({
    id: "scope-casing",
    type: "line",
    source: "scope",
    paint: { "line-color": "#0b1014", "line-opacity": 0.5, "line-width": 4 },
  });
  m.addLayer({
    id: "scope-line",
    type: "line",
    source: "scope",
    paint: { "line-color": "#e3ece7", "line-opacity": 0.85, "line-width": 1.5, "line-dasharray": [3, 2] },
  });
  m.addLayer({
    id: "outline-line",
    type: "line",
    source: "outlines",
    minzoom: 10,
    paint: { "line-color": TIER_PAINT, "line-opacity": FADED, "line-width": ["case", on("selected"), 2.5, 1.2] },
  });
  m.addLayer({
    id: "places",
    type: "circle",
    source: "places",
    paint: {
      "circle-color": TIER_PAINT,
      "circle-opacity": FADED,
      "circle-radius": ["case", on("selected"), 8, 5],
      "circle-stroke-color": "#0b1014",
      "circle-stroke-opacity": FADED,
      "circle-stroke-width": ["case", on("selected"), 3, 1.5],
    },
  });
}

/** Every [lon, lat] of a GeoJSON geometry's coordinates, however deeply nested. */
export function positions(c: unknown): number[][] {
  if (!Array.isArray(c)) return [];
  return typeof c[0] === "number" ? [c as number[]] : c.flatMap(positions);
}

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

export function usePlacesLayer(map: MapLibreMap | null, padding: PaddingOptions) {
  const { places } = usePicked();
  const view = useApp2((s) => s.view);
  const selected = useApp2((s) => s.selected);
  const pickedHere = useRef<string | null>(null);
  const round = view ? shownRound(view) : null;
  const scope = round && view ? (view.scopes[round.search_id] ?? null) : null;

  useEffect(() => {
    if (!map) return;
    addLayers(map);
    const click = (e: { point: { x: number; y: number } }) => {
      const hit = map.queryRenderedFeatures([e.point.x, e.point.y], { layers: ["places"] })[0];
      const id = hit ? String(hit.properties.id) : null;
      pickedHere.current = id;
      if (id || getApp2().selected) setApp2({ selected: id });
    };
    const enter = () => (map.getCanvas().style.cursor = "pointer");
    const leave = () => (map.getCanvas().style.cursor = "");
    map.on("click", click);
    map.on("mouseenter", "places", enter);
    map.on("mouseleave", "places", leave);
    return () => {
      map.off("click", click);
      map.off("mouseenter", "places", enter);
      map.off("mouseleave", "places", leave);
    };
  }, [map]);

  useEffect(() => {
    if (!map) return;
    const { points, outlines } = placeFeatures(places);
    (map.getSource("places") as GeoJSONSource | undefined)?.setData(points);
    (map.getSource("outlines") as GeoJSONSource | undefined)?.setData(outlines);
  }, [map, places]);

  useEffect(() => {
    if (!map) return;
    const polygon = scope?.polygon as Geometry | null | undefined;
    (map.getSource("scope") as GeoJSONSource | undefined)?.setData(
      polygon ? { type: "Feature", geometry: polygon, properties: {} } : EMPTY,
    );
  }, [map, scope]);

  // A new round: fit its places (or its scope while none are listed yet) into view.
  const roundId = round?.round_id ?? null;
  const fitKey = places.length ? roundId : scope?.id;
  useEffect(() => {
    if (!map || !fitKey) return;
    const coords: number[][] = places.length
      ? places.map((p) => [p.lon, p.lat])
      : positions((scope?.polygon as { coordinates?: unknown } | null)?.coordinates);
    if (!coords.length) return;
    const xs = coords.map((c) => c[0]!);
    const ys = coords.map((c) => c[1]!);
    map.fitBounds([Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], {
      padding,
      maxZoom: 11,
      duration: reduced() ? 0 : 900,
    });
    // Only when another round or scope is shown, not on every poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, fitKey]);

  // The picked place: highlighted; flown to when it was picked in the sidebar.
  useEffect(() => {
    if (!map || !selected) return;
    for (const s of ["places", "outlines"]) map.setFeatureState({ source: s, id: selected }, { selected: true });
    const p = places.find((x) => x.place_id === selected);
    if (p && pickedHere.current !== selected) {
      map.easeTo({ center: [p.lon, p.lat], zoom: Math.max(map.getZoom(), 13), padding, duration: reduced() ? 0 : 800 });
    }
    pickedHere.current = null;
    return () => {
      if (map.getSource("places"))
        for (const s of ["places", "outlines"]) map.setFeatureState({ source: s, id: selected }, { selected: false });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, selected]);
}
