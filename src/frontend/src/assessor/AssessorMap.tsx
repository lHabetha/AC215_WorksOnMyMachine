// The map of the change explorer: MassGIS's own aerial tiles (spring 2025, with a switch to spring 2023) on top of the
// USGS National Map imagery (public domain) as a seamless background, so the MassGIS tiles never end in black steps
// at sea. Everything outside Cape Cod (Barnstable County, the area the comparison covers) is dimmed behind one clean
// outline, and the view starts there. The changes as dots (grouped when zoomed out, so 5,000 stay readable), the open property's parcel line, and a click
// on any parcel to open it. The same map is the large pane beside the list and the small locator beside a property.
import { useEffect, useRef, useState } from "react";
import { MapLibreMap, Marker, setWorkerUrl, type GeoJSONSource, type LngLatBoundsLike } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { at, type ChangePoints, type Meta, type Property } from "./api";
import { CAPE_COD_BOUNDS, CAPE_COD_RING } from "./capeCod";
import { kindLabel, STATUS_WORD, TEXT } from "./words";

setWorkerUrl(workerUrl);

const SERVICES = "https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services";
const TILES = {
  after: `${SERVICES}/Massachusetts_Aerial_Imagery_2025/MapServer/tile/{z}/{y}/{x}`,
  before: `${SERVICES}/orthos2023/MapServer/tile/{z}/{y}/{x}`,
} as const;
// Background only: USDA/USGS The National Map orthoimagery, public domain. Never used to find changes.
const BASE = "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}";
const MAX_BOUNDS: [number, number, number, number] = [-75.5, 40.2, -68, 44];
const FADE_IN = ["interpolate", ["linear"], ["zoom"], 11, 0, 12.5, 1] as [
  "interpolate",
  ["linear"],
  ["zoom"],
  ...number[],
];
const CAPE_COD: LngLatBoundsLike = CAPE_COD_BOUNDS;
// A box over the whole map with Cape Cod cut out of it: the dimmed area outside.
const OUTSIDE = {
  type: "Feature" as const,
  properties: {},
  geometry: {
    type: "Polygon" as const,
    coordinates: [
      [
        [MAX_BOUNDS[0], MAX_BOUNDS[1]],
        [MAX_BOUNDS[2], MAX_BOUNDS[1]],
        [MAX_BOUNDS[2], MAX_BOUNDS[3]],
        [MAX_BOUNDS[0], MAX_BOUNDS[3]],
        [MAX_BOUNDS[0], MAX_BOUNDS[1]],
      ],
      CAPE_COD_RING,
    ],
  },
};
const CAPE_LINE = {
  type: "Feature" as const,
  properties: {},
  geometry: { type: "LineString" as const, coordinates: CAPE_COD_RING },
};
const CLICK_ZOOM = 15; // from here on a click opens the parcel under it
export const CHANGE = "#ffc53d";

type Year = "before" | "after";
interface Props {
  meta: Meta | null;
  points: ChangePoints | null;
  property: Property | null; // the open property: its parcel line, and the map goes there
  selected: string | null;
  hovered: string | null;
  small: boolean; // the locator beside a property
  names: { beforeYear: string; afterYear: string; before: string; after: string };
  onOpen: (id: string) => void;
  onHover: (id: string | null) => void;
}

const EMPTY: ChangePoints = { type: "FeatureCollection", features: [] };

function boundsOf(points: ChangePoints): [number, number, number, number] | null {
  let b: [number, number, number, number] | null = null;
  for (const f of points.features) {
    const [x, y] = f.geometry.coordinates;
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    b = b ? [Math.min(b[0], x), Math.min(b[1], y), Math.max(b[2], x), Math.max(b[3], y)] : [x, y, x, y];
  }
  return b;
}

export default function AssessorMap(props: Props) {
  const { meta, points, property, selected, hovered, small, names } = props;
  const box = useRef<HTMLDivElement>(null);
  const [map, setMap] = useState<MapLibreMap | null>(null);
  const [failed, setFailed] = useState(false);
  const [year, setYear] = useState<Year>("after");
  const [note, setNote] = useState<string | null>(null);
  const tip = useRef<HTMLDivElement>(null);
  const calls = useRef(props);
  useEffect(() => {
    calls.current = props;
  });

  useEffect(() => {
    let m: MapLibreMap;
    try {
      m = new MapLibreMap({
        container: box.current!,
        style: {
          version: 8,
          sources: {
            base: { type: "raster", tiles: [BASE], tileSize: 256, minzoom: 6, maxzoom: 16 },
            outside: { type: "geojson", data: OUTSIDE },
            capeLine: { type: "geojson", data: CAPE_LINE },
            after: { type: "raster", tiles: [TILES.after], tileSize: 256, minzoom: 7, maxzoom: 20 },
            before: { type: "raster", tiles: [TILES.before], tileSize: 256, minzoom: 7, maxzoom: 20 },
            changes: {
              type: "geojson",
              data: EMPTY,
              cluster: true,
              clusterRadius: 58,
              clusterMaxZoom: 14,
              promoteId: "id",
            },
            parcel: { type: "geojson", data: EMPTY },
          },
          layers: [
            // Open sea where no background tile exists: about the colour of the water in the USGS imagery.
            { id: "ground", type: "background", paint: { "background-color": "#23415a" } },
            { id: "base", type: "raster", source: "base", paint: { "raster-saturation": -0.15 } },
            // The MassGIS photos fade in from about street level; zoomed out, the seamless background is enough.
            { id: "after", type: "raster", source: "after", paint: { "raster-opacity": FADE_IN } },
            {
              id: "before",
              type: "raster",
              source: "before",
              layout: { visibility: "none" },
              paint: { "raster-opacity": FADE_IN },
            },
            {
              id: "outside",
              type: "fill",
              source: "outside",
              paint: {
                "fill-color": "#10161c",
                "fill-opacity": ["interpolate", ["linear"], ["zoom"], 8, 0.74, 14, 0.5],
              },
            },
            {
              id: "cape-line",
              type: "line",
              source: "capeLine",
              paint: { "line-color": "rgba(255,255,255,0.55)", "line-width": 1.2 },
            },
            {
              id: "parcel-case",
              type: "line",
              source: "parcel",
              paint: { "line-color": "rgba(0,0,0,0.65)", "line-width": 5 },
            },
            { id: "parcel", type: "line", source: "parcel", paint: { "line-color": "#ffffff", "line-width": 2 } },
            {
              id: "dots",
              type: "circle",
              source: "changes",
              filter: ["!", ["has", "point_count"]],
              paint: {
                "circle-radius": [
                  "interpolate",
                  ["linear"],
                  ["zoom"],
                  9,
                  ["case", ["boolean", ["feature-state", "on"], false], 7.5, 4.5],
                  16,
                  ["case", ["boolean", ["feature-state", "on"], false], 10, 7],
                ],
                "circle-color": ["case", ["==", ["get", "status"], "unsure"], "#192129", CHANGE],
                "circle-stroke-color": [
                  "case",
                  ["boolean", ["feature-state", "on"], false],
                  "#ffffff",
                  ["==", ["get", "status"], "unsure"],
                  CHANGE,
                  "#192129",
                ],
                "circle-stroke-width": ["case", ["boolean", ["feature-state", "on"], false], 3, 2],
              },
            },
          ],
        },
        bounds: CAPE_COD,
        fitBoundsOptions: { padding: 24 },
        maxBounds: MAX_BOUNDS,
        minZoom: 7,
        maxZoom: 21,
        maxPitch: 0,
        attributionControl: false, // the credit is the line at the bottom of the window, always in view
        renderWorldCopies: false,
      });
    } catch {
      // No WebGL: the list and the photos still work.
      queueMicrotask(() => setFailed(true));
      return;
    }
    m.dragRotate.disable();
    m.touchZoomRotate.disableRotation();
    m.keyboard.disableRotation();
    m.once("style.load", () => setMap(m));
    const resize = new ResizeObserver(() => m.resize());
    resize.observe(box.current!);

    let noteTimer = 0;
    const say = (text: string) => {
      setNote(text);
      clearTimeout(noteTimer);
      noteTimer = window.setTimeout(() => setNote(null), 2600);
    };
    m.on("click", (e) => {
      const dot = m.queryRenderedFeatures(e.point, { layers: ["dots"] })[0];
      const id = dot?.properties?.id as string | undefined;
      if (id) return calls.current.onOpen(id);
      if (m.getZoom() < CLICK_ZOOM) return say(TEXT.zoomToClick);
      at(e.lngLat.lng, e.lngLat.lat)
        .then((r) => (r.items?.[0] ? calls.current.onOpen(r.items[0].id) : say(TEXT.noParcel)))
        .catch(() => say(TEXT.offline));
    });
    // The dot under the pointer says what it is, and its row in the list lights up.
    m.on("mousemove", "dots", (e) => {
      m.getCanvas().style.cursor = "pointer";
      const f = e.features?.[0];
      const p = f?.properties as { id?: string; address?: string; status?: string; kinds?: string } | undefined;
      calls.current.onHover(p?.id ?? null);
      const el = tip.current;
      if (!el || !f || f.geometry.type !== "Point" || !p?.address) return;
      const at = m.project(f.geometry.coordinates as [number, number]);
      el.replaceChildren();
      const strong = document.createElement("strong");
      strong.textContent = p.address;
      el.append(strong);
      // The points carry kinds, not sentences. MapLibre hands the array back as JSON text.
      let kinds: string[] = [];
      try {
        const k: unknown = JSON.parse(p.kinds ?? "[]");
        if (Array.isArray(k)) kinds = k.map(String);
      } catch {
        // an unknown shape: the address alone
      }
      const words = kinds.map((k) => kindLabel(calls.current.meta, k)).join(", ");
      const line = [words, p.status === "unsure" ? STATUS_WORD.unsure : ""].filter(Boolean).join(" · ");
      if (line) el.append(line);
      el.style.transform = `translate(${Math.round(at.x)}px, ${Math.round(at.y)}px)`;
      el.dataset.side = at.x > m.getContainer().clientWidth - 300 ? "left" : "right";
      el.hidden = false;
    });
    m.on("mouseleave", "dots", () => {
      m.getCanvas().style.cursor = "";
      calls.current.onHover(null);
      if (tip.current) tip.current.hidden = true;
    });
    m.on("movestart", () => {
      if (tip.current) tip.current.hidden = true;
    });

    // Groups of dots are plain buttons over the map: their numbers need no map font from anywhere.
    const groups = new Map<number, Marker>();
    const regroup = () => {
      if (!m.getSource("changes") || !m.isSourceLoaded("changes")) return;
      const seen = new Set<number>();
      for (const f of m.querySourceFeatures("changes", { filter: ["has", "point_count"] })) {
        const id = f.properties.cluster_id as number;
        if (seen.has(id) || f.geometry.type !== "Point") continue;
        seen.add(id);
        if (groups.has(id)) continue;
        const n = f.properties.point_count as number;
        const el = document.createElement("button");
        el.type = "button";
        el.className = "map-group";
        el.dataset.size = n >= 500 ? "l" : n >= 50 ? "m" : "s";
        el.textContent = (f.properties.point_count_abbreviated as string | number).toString();
        el.setAttribute("aria-label", `${n} changes here. Zoom in.`);
        const lngLat = f.geometry.coordinates as [number, number];
        el.addEventListener("click", (ev) => {
          ev.stopPropagation();
          void (m.getSource("changes") as GeoJSONSource)
            .getClusterExpansionZoom(id)
            .then((zoom) => m.easeTo({ center: lngLat, zoom: zoom + 0.4 }));
        });
        groups.set(id, new Marker({ element: el }).setLngLat(lngLat).addTo(m));
      }
      for (const [id, marker] of groups)
        if (!seen.has(id)) {
          marker.remove();
          groups.delete(id);
        }
    };
    // On every drawn frame, as MapLibre's own example does: the groups change while the map zooms.
    m.on("render", regroup);

    return () => {
      clearTimeout(noteTimer);
      resize.disconnect();
      setMap(null);
      m.remove();
    };
  }, []);

  // The dots, and where the map looks: all of them at first, the open property while one is open, back to them after.
  const fitted = useRef<ChangePoints | "towns" | null>(null);
  const propertyId = property?.id ?? null;
  const propertyBox = property?.bbox;
  useEffect(() => {
    if (!map) return;
    (map.getSource("changes") as GeoJSONSource).setData(points ?? EMPTY);
  }, [map, points]);
  useEffect(() => {
    if (!map) return;
    const quick = { animate: false } as const;
    if (propertyId && propertyBox) {
      const [w, s, e, n] = propertyBox;
      map.resize();
      map.fitBounds([w, s, e, n], { ...quick, padding: small ? 44 : 120, maxZoom: 20 });
      fitted.current = null; // back at the list, show its dots again
      return;
    }
    // Without points (they are loading, or failed) the map still goes to the towns of the release, once.
    const towns = meta?.towns ?? [];
    if (points ? fitted.current === points : fitted.current !== null || !towns.length) return;
    fitted.current = points ?? "towns";
    const b = points ? boundsOf(points) : null;
    // room for the year switch above and the legend below, so no dot starts under a control
    if (b) map.fitBounds(b, { ...quick, padding: { top: 72, bottom: 72, left: 56, right: 56 }, maxZoom: 16 });
    else if (towns.length)
      map.fitBounds(
        [
          Math.min(...towns.map((t) => t.bbox[0])),
          Math.min(...towns.map((t) => t.bbox[1])),
          Math.max(...towns.map((t) => t.bbox[2])),
          Math.max(...towns.map((t) => t.bbox[3])),
        ],
        { ...quick, padding: 24 },
      );
  }, [map, points, meta, propertyId, propertyBox, small]);

  useEffect(() => {
    if (!map) return;
    (map.getSource("parcel") as GeoJSONSource).setData(
      property?.geometry ? { type: "Feature", geometry: property.geometry, properties: {} } : EMPTY,
    );
  }, [map, property]);

  // The dot of the open property, and of the list row under the pointer, stand out.
  useEffect(() => {
    if (!map) return;
    const ids = [selected, hovered].filter((x): x is string => !!x);
    for (const id of ids) map.setFeatureState({ source: "changes", id }, { on: true });
    return () => {
      for (const id of ids) if (map.getSource("changes")) map.removeFeatureState({ source: "changes", id });
    };
  }, [map, selected, hovered, points]);

  useEffect(() => {
    if (!map) return;
    map.setLayoutProperty("before", "visibility", year === "before" ? "visible" : "none");
    map.setLayoutProperty("after", "visibility", year === "after" ? "visible" : "none");
  }, [map, year]);

  return (
    <div className="amap" data-small={small || undefined}>
      <div
        ref={box}
        className="amap-canvas"
        role="region"
        aria-label="Map of the changes. Click a parcel to open it."
      />
      {failed && <p className="amap-failed">This browser cannot draw the map. The list and the photos still work.</p>}
      {!failed && (
        <>
          <div className="seg amap-year" role="group" aria-label="Photo on the map">
            {(["before", "after"] as const).map((y) => (
              <button key={y} type="button" aria-pressed={year === y} onClick={() => setYear(y)}>
                {small ? names[`${y}Year`] : names[y]}
              </button>
            ))}
          </div>
          <div className="amap-zoom">
            <button type="button" aria-label="Zoom in" onClick={() => map?.zoomIn()}>
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M8 3v10M3 8h10" />
              </svg>
            </button>
            <button type="button" aria-label="Zoom out" onClick={() => map?.zoomOut()}>
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M3 8h10" />
              </svg>
            </button>
          </div>
          <div className="amap-tip" ref={tip} hidden aria-hidden="true" />
          {!small && !!points?.features.length && (
            <ul className="amap-legend" aria-label="What the dots mean">
              <li data-tone="changed">Likely</li>
              <li data-tone="unsure">Uncertain</li>
            </ul>
          )}
          <p className="amap-note" role="status">
            {note}
          </p>
        </>
      )}
    </div>
  );
}
