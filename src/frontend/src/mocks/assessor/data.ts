// Sample data for assessor mode's mock backend (docs/assessor/CONTRACT.md). EVERYTHING here is invented: the streets,
// the house numbers, the findings and the record values. Only the town and village names are real, so the map has
// somewhere to go; their centre points are recalled from memory [verify] and no property stands where its dot is.
// No DOM in this file: the queries below are tested in Node.
import type {
  Card,
  ChangePoints,
  Filters,
  Finding,
  List,
  Meta,
  Property,
  Review,
  SearchResult,
  Suggestion,
} from "../../assessor/api";
import { boxRing, buildScene, changeRing, lotLonLat, rng, type ChangeKind, type ChangeSpec, type Scene } from "./scene";

export const RELEASE = "sample-2026-11";
export const ATTRIBUTION = "MassGIS (Bureau of Geographic Information), Commonwealth of Massachusetts";

const TOWNS = [
  { id: 20, name: "Barnstable", fy: 2025 },
  { id: 351, name: "Yarmouth", fy: 2024 },
] as const;
// [village, town index, lon, lat]
const VILLAGES: [string, number, number, number][] = [
  ["Hyannis", 0, -70.2962, 41.6525],
  ["Centerville", 0, -70.3478, 41.6487],
  ["Osterville", 0, -70.387, 41.6284],
  ["Cotuit", 0, -70.437, 41.6165],
  ["Marstons Mills", 0, -70.4117, 41.6562],
  ["West Barnstable", 0, -70.374, 41.7057],
  ["Barnstable", 0, -70.2995, 41.7001],
  ["South Yarmouth", 1, -70.1848, 41.6668],
  ["West Yarmouth", 1, -70.2411, 41.6501],
  ["Yarmouth Port", 1, -70.2253, 41.7018],
];

export const KIND_LABELS: Record<string, string> = {
  new_building: "New building",
  addition: "Addition",
  outbuilding: "Garage or outbuilding",
  pool: "Pool",
  deck: "Deck, porch or patio",
  solar: "Solar panels",
  paving: "Driveway or paving",
  dock: "Dock or pier",
  demolition: "Building removed",
  site_work: "Construction under way",
  other: "Other change",
  seawall: "Seawall",
};

type Status = "changed" | "unsure" | "none" | "not_checked";
interface Spec {
  number: string;
  street: string;
  village: string | null;
  town?: number; // index into TOWNS when the village is null
  status: Status;
  changes: string; // "pool", "pool?" (possible), "pool:round+deck", "" for none
  lot?: [number, number]; // frontage and depth in feet
  records?: number;
  bare?: boolean; // a thin record: most values null
  views?: boolean; // a second, closer picture
  spot?: boolean; // only the new building outline was checked here (checked.whole = false)
  noPhotos?: boolean; // as the API answers before the comparison has run: no pictures at all
}

const S = (
  number: string,
  street: string,
  village: string | null,
  status: Status,
  changes = "",
  more: Partial<Spec> = {},
): Spec => ({ number, street, village, status, changes, ...more });

const SPECS: Spec[] = [
  S("12", "Quahog Hollow Road", "Hyannis", "changed", "pool"),
  S("48", "Quahog Hollow Road", "Hyannis", "changed", "pool+deck"),
  // as in the real release: a pool and the patio around it (1 and 2), and a property with three findings
  S("49", "Brant Way", "Hyannis", "changed", "pool+deck:around", { lot: [95, 150] }),
  S("51", "Brant Way", "Hyannis", "changed", "pool+deck:around+outbuilding", { lot: [110, 160] }),
  S("7", "Saltmeadow Lane", "Hyannis", "changed", "deck"),
  S("131", "Saltmeadow Lane", "Hyannis", "changed", "addition:big"),
  S("5", "Fiddler Crab Court", "Hyannis", "changed", "deck", { lot: [30, 46] }),
  S("19", "Pitch Pine Circle", "Centerville", "changed", "outbuilding:big"),
  S("22", "Pitch Pine Circle", "Centerville", "changed", "pool:round"),
  S("305", "Old Cranberry Bog Way", "Centerville", "changed", "solar"),
  S("64", "Herring Run Drive", "Osterville", "changed", "dock", { lot: [110, 190] }),
  S("70", "Herring Run Drive", "Osterville", "changed", "pool:big+outbuilding", { lot: [130, 170], views: true }),
  S("9", "Windlass Way", "Osterville", "changed", "new_building"),
  // a village where only new building outlines were checked: one finding, nothing else looked for
  S("250", "Captain Nye's Road", "Yarmouth Port", "changed", "new_building", { spot: true }),
  S("15", "Windlass Way", "Osterville", "changed", "site_work"),
  S("410", "Sandplain Road", "Marstons Mills", "changed", "demolition"),
  S("418", "Sandplain Road", "Marstons Mills", "changed", "addition"),
  S("1187", "Old Barnstable-Falmouth County Road Extension, Unit 14B", "Marstons Mills", "changed", "deck", {
    records: 12,
  }),
  S("26", "Bayberry Knoll", "Cotuit", "changed", "paving"),
  S("3", "Tern Island Road", "Cotuit", "changed", "seawall", { lot: [120, 160] }),
  S("88", "Tern Island Road", "Cotuit", "changed", "dock+deck", { lot: [100, 180] }),
  S("57", "Scrub Oak Path", "West Barnstable", "changed", "outbuilding"),
  S("201", "Scrub Oak Path", "West Barnstable", "changed", "solar+deck"),
  S("900", "Great Marsh Farm Road", "West Barnstable", "changed", "outbuilding:big", { lot: [620, 110], views: true }),
  S("14", "Lantern Hill Road", "Barnstable", "changed", "addition"),
  S("77", "Sea Lavender Street", null, "changed", "pool", { town: 0 }),
  S("33", "Marsh Elder Lane", "South Yarmouth", "changed", "pool"),
  S("35", "Marsh Elder Lane", "South Yarmouth", "changed", "pool:round+deck"),
  S("6", "Kettle Pond Way", "West Yarmouth", "changed", "addition:big"),
  S("112", "Kettle Pond Way", "West Yarmouth", "changed", "outbuilding:big"),
  S("240", "Captain Nye's Road", "West Yarmouth", "changed", "other"),
  S("21", "Quahog Hollow Road", "Hyannis", "unsure", "pool:round?"),
  S("140", "Saltmeadow Lane", "Hyannis", "unsure", "deck?"),
  S("31", "Pitch Pine Circle", "Centerville", "unsure", "outbuilding?"),
  S("311", "Old Cranberry Bog Way", "Centerville", "unsure", "paving?"),
  S("76", "Herring Run Drive", "Osterville", "unsure", "addition?"),
  S("424", "Sandplain Road", "Marstons Mills", "unsure", "pool?:noshape"),
  S("30", "Bayberry Knoll", "Cotuit", "unsure", "other?"),
  S("60", "Scrub Oak Path", "West Barnstable", "unsure", "deck?"),
  S("41", "Marsh Elder Lane", "South Yarmouth", "unsure", "pool:round?"),
  S("118", "Kettle Pond Way", "West Yarmouth", "unsure", "solar?"),
  S("14", "Quahog Hollow Road", "Hyannis", "none"),
  S("16", "Quahog Hollow Road", "Hyannis", "none"),
  S("9", "Saltmeadow Lane", "Hyannis", "none"),
  S("25", "Pitch Pine Circle", "Centerville", "none"),
  S("66", "Herring Run Drive", "Osterville", "none"),
  S("20", "Lantern Hill Road", "Barnstable", "none"),
  S("37", "Marsh Elder Lane", "South Yarmouth", "none"),
  S("8", "Kettle Pond Way", "West Yarmouth", "none"),
  S("11", "Windlass Way", "Osterville", "not_checked", "", { bare: true }),
  S("59", "Scrub Oak Path", "West Barnstable", "not_checked", "", { noPhotos: true }),
  S("244", "Captain Nye's Road", "Yarmouth Port", "not_checked", "", { bare: true }),
  S("2", "Fiddler Crab Court", "Hyannis", "not_checked", "", { lot: [30, 46] }),
];

const STREETS = [...new Set(SPECS.map((s) => s.street).filter((s) => !s.includes(",")))];
const MANY_KINDS = ["pool", "pool:round", "deck", "addition", "outbuilding", "solar", "paving", "pool+deck", "other"];

/** `n` generated properties for the "5,000 results" check. */
function manySpecs(n: number): Spec[] {
  const r = rng(4242);
  return Array.from({ length: n }, (_, i) => {
    const sure = r() < 0.72;
    const kind = MANY_KINDS[Math.floor(r() * MANY_KINDS.length)];
    const changes = sure ? kind : `${kind.split("+")[0]}?`;
    const village = VILLAGES[Math.floor(r() * VILLAGES.length)][0];
    return S(String(2 + i * 2), STREETS[i % STREETS.length], village, sure ? "changed" : "unsure", changes);
  });
}

function parseChanges(text: string): ChangeSpec[] {
  if (!text) return [];
  return text.split("+").map((part) => {
    const possible = part.includes("?");
    const [head, ...flags] = part.replace("?", "").split(":");
    return {
      kind: head as ChangeKind,
      level: possible ? "possible" : "likely",
      round: flags.includes("round"),
      big: flags.includes("big"),
      around: flags.includes("around"),
      noShape: flags.includes("noshape"),
    };
  });
}

const round10 = (n: number) => Math.round(n / 10) * 10;
const usd = (n: number) => `$${n.toLocaleString("en-US")}`;
const confidenceLabel = (c: number) => (c >= 0.8 ? "High" : c >= 0.55 ? "Medium" : "Low");

function sentence(c: ChangeSpec, area: number): string {
  const about = `about ${round10(area).toLocaleString("en-US")} sq ft`;
  const maybe = c.level === "possible";
  switch (c.kind) {
    case "pool":
      if (maybe) return `Possibly a new ${c.round ? "above-ground " : ""}pool. A tree hides part of it.`;
      return c.round ? `Added an above-ground pool, ${about}.` : `Built an in-ground pool, ${about}.`;
    case "deck":
      if (c.around) return `Laid a patio around the pool, ${about}.`;
      return maybe ? "Possibly a new deck behind the house." : `Added a deck behind the house, ${about}.`;
    case "addition":
      return maybe ? "The house may have grown on one side." : `The house grew on one side, ${about}.`;
    case "outbuilding":
      if (maybe) return "Possibly a new shed. It could be a parked trailer.";
      return c.big ? `Built a detached garage, ${about}.` : `Added a shed, ${about}.`;
    case "solar":
      return maybe ? "Possibly new solar panels on the roof." : "Added solar panels on the roof.";
    case "paving":
      return maybe ? "The driveway may be wider." : `Widened the driveway, ${about}.`;
    case "dock":
      return "Built a dock.";
    case "demolition":
      return "A shed was removed.";
    case "site_work":
      return "Ground cleared and a foundation poured. No building yet.";
    case "new_building":
      return `Built a house on a lot that was empty, ${about}.`;
    case "seawall":
      return "Built a seawall along the shore.";
    default:
      return maybe ? "Something new stands in the back yard. Unclear what." : "A new paved court in the back yard.";
  }
}

const photoUrl = (id: string, view: number, year: "before" | "after") =>
  `/api/v1/assessor/photos/${id}/${view}/${year}?r=${RELEASE}`;

export interface Sample {
  property: Property;
  scenes: Scene[]; // one per view
  search: string; // normalised address for suggestions
  number: number;
  streetKey: string;
}

const ABBREVIATIONS: Record<string, string> = {
  rd: "road",
  ln: "lane",
  dr: "drive",
  st: "street",
  cir: "circle",
  ct: "court",
  ext: "extension",
};
export const normalise = (text: string) =>
  text
    .toLowerCase()
    .replace(/['’]/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .split(" ")
    .filter(Boolean)
    .map((w) => ABBREVIATIONS[w] ?? w)
    .join(" ");

function build(spec: Spec, index: number): Sample {
  const r = rng(1000 + index * 7919);
  const pick = (lo: number, hi: number) => Math.round(lo + (hi - lo) * r());
  const villageRow = VILLAGES.find((v) => v[0] === spec.village);
  const townIndex = villageRow ? villageRow[1] : (spec.town ?? 0);
  const town = TOWNS[townIndex];
  const centre = villageRow ?? VILLAGES.find((v) => v[1] === townIndex)!;
  const lon = +(centre[2] + (r() - 0.5) * 0.03).toFixed(6);
  const lat = +(centre[3] + (r() - 0.5) * 0.02).toFixed(6);
  const id = `F_${900000 + index}_${2700000 + index * 37}`;
  const changes = parseChanges(spec.changes);
  const [width, depth] = spec.lot ?? [pick(70, 105), pick(105, 150)];
  const scene = buildScene({ seed: 77 + index * 131, width, depth, changes });
  const scenes = [scene];
  if (spec.views && scene.changes.length) {
    const b = scene.changes[0].box;
    scenes.push({ ...scene, widthFt: 150, cx: b.x + b.w / 2, cy: b.y + b.h / 2 + 12 });
  }
  const findingView = scenes.length - 1;

  const bare = spec.bare ?? false;
  const yearBuilt = scene.houseBefore ? pick(1946, 2009) : null;
  const bldArea = scene.house ? pick(1100, 2900) : null;
  const otherVal = r() < 0.5 ? 0 : pick(4, 40) * 500;
  const bldgVal = scene.house ? pick(180, 620) * 1000 : 0;
  const landVal = pick(160, 540) * 1000;
  const record: Property["record"] = bare
    ? {
        fy: null,
        records: 1,
        use: null,
        year_built: null,
        bld_area: null,
        res_area: null,
        stories: null,
        style: null,
        units: null,
        bldg_val: null,
        land_val: null,
        other_val: null,
        total_val: null,
      }
    : {
        fy: town.fy,
        records: spec.records ?? 1,
        use: spec.records ? "Condominium" : scene.house ? "Single family" : "Developable residential land",
        year_built: yearBuilt,
        bld_area: bldArea,
        res_area: bldArea ? Math.round(bldArea * 0.82) : null,
        stories: scene.house ? [1, 1.5, 2][index % 3] : null,
        style: scene.house ? ["Cape Cod", "Ranch", "Colonial", "Contemporary"][index % 4] : null,
        units: spec.records ?? (scene.house ? 1 : null),
        bldg_val: bldgVal,
        land_val: landVal,
        other_val: otherVal,
        total_val: bldgVal + landVal + otherVal,
      };

  const findings: Finding[] = scene.changes.map((c, i) => {
    const likely = c.level === "likely";
    const confidence = likely ? +(0.8 + r() * 0.17).toFixed(2) : +(0.34 + r() * 0.24).toFixed(2);
    const measured = !["solar", "dock", "seawall", "site_work"].includes(c.kind) && !c.noShape && likely;
    const area = measured ? round10(c.areaSqft) : null;
    let recordCheck: Finding["record_check"] = "unknown";
    let recordText: string | null = null;
    if (!bare && ["pool", "deck", "outbuilding"].includes(c.kind)) {
      recordCheck = otherVal === 0 ? "maybe_missing" : "maybe_recorded";
      recordText =
        otherVal === 0
          ? `The record values other structures at $0 (FY ${town.fy}). This may be missing.`
          : `The record values other structures at ${usd(otherVal)} (FY ${town.fy}). This may already be counted.`;
    } else if (!bare && (c.kind === "addition" || c.kind === "new_building")) {
      recordCheck = c.kind === "new_building" ? "maybe_missing" : "unknown";
      recordText =
        c.kind === "new_building"
          ? `The record shows no building (FY ${town.fy}).`
          : `The record's building area is ${(bldArea ?? 0).toLocaleString("en-US")} sq ft (FY ${town.fy}). It does not say when that last changed.`;
    }
    return {
      id: `${id}-${i + 1}`,
      kind: c.kind,
      label: c.kind === "pool" ? (c.round ? "Above-ground pool" : "In-ground pool") : (KIND_LABELS[c.kind] ?? c.kind),
      level: c.level,
      summary: sentence(c, c.areaSqft),
      confidence,
      confidence_label: confidenceLabel(confidence),
      area_sqft: area,
      area_low: area ? round10(area * 0.88) : null,
      area_high: area ? round10(area * 1.12) : null,
      view: findingView,
      shape: c.noShape ? null : changeRing(scenes[findingView], c),
      record_check: recordCheck,
      record_text: recordText,
    };
  });

  const top = findings[0];
  const confidence =
    spec.status === "none" ? +(0.88 + r() * 0.1).toFixed(2) : spec.status === "not_checked" ? 0 : top.confidence;
  const summary =
    spec.status === "none"
      ? "No visible change."
      : spec.status === "not_checked"
        ? spec.noPhotos
          ? "Not checked yet."
          : "Not checked. The spring 2023 photo is missing here."
        : findings.map((f) => f.summary).join(" ");
  let focus: Card["focus"] = null;
  if (top?.shape) {
    const xs = top.shape.map((p) => p[0]);
    const ys = top.shape.map((p) => p[1]);
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    focus = { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
  }
  const areas = findings.map((f) => f.area_sqft).filter((a): a is number => a !== null);
  const address = `${spec.number} ${spec.street}`;
  const ring = lotLonLat(scene, lon, lat);
  const lons = ring.map((p) => p[0]);
  const lats = ring.map((p) => p[1]);

  const property: Property = {
    id,
    address,
    village: spec.village,
    town: town.name,
    lon,
    lat,
    status: spec.status,
    summary,
    confidence,
    confidence_label: confidenceLabel(confidence),
    kinds: [...new Set(findings.map((f) => f.kind))],
    area_sqft: areas.length ? areas.reduce((a, b) => a + b, 0) : null,
    before_url: spec.noPhotos ? "" : photoUrl(id, findingView, "before"),
    after_url: spec.noPhotos ? "" : photoUrl(id, findingView, "after"),
    focus,
    review: null,
    bbox: [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)],
    geometry: { type: "Polygon", coordinates: [ring] },
    area_lot_sqft: bare ? null : width * depth,
    views: (spec.noPhotos ? [] : scenes).map((s, v) => ({
      view: v,
      label: v === 0 ? "Whole lot" : "Closer",
      before_url: photoUrl(id, v, "before"),
      after_url: photoUrl(id, v, "after"),
      width_ft: Math.round(s.widthFt),
      m_per_px: +((s.widthFt * 0.3048) / 1024).toFixed(4),
      outline: [boxRing(s, s.lot)],
    })),
    findings,
    record,
    checked: {
      method: spec.noPhotos
        ? "not checked"
        : spec.spot
          ? "Only new building outlines were checked here, not the whole property"
          : "Sample data: first look, then a close-up check",
      whole: !spec.spot,
      before: "Spring 2023",
      after: "Spring 2025",
    },
  };
  const streetKey = normalise(spec.street);
  return {
    property,
    scenes,
    number: parseInt(spec.number, 10),
    streetKey,
    search: normalise(`${address} ${spec.village ?? ""} ${town.name}`),
  };
}

export interface World {
  samples: Sample[];
  byId: Map<string, Sample>;
}
export type WorldSize = "normal" | "empty" | "one" | "many";

const worlds = new Map<WorldSize, World>();
export function world(size: WorldSize = "normal"): World {
  let w = worlds.get(size);
  if (!w) {
    const specs =
      size === "many"
        ? [...SPECS, ...manySpecs(5000 - SPECS.filter((s) => s.changes).length)]
        : size === "empty"
          ? SPECS.filter((s) => !s.changes)
          : size === "one"
            ? [...SPECS.filter((s) => !s.changes), SPECS[0]]
            : SPECS;
    const fixed = new Map(SPECS.map((s, i) => [s, i]));
    const samples = specs.map((s, i) => build(s, fixed.get(s) ?? i + 100));
    w = { samples, byId: new Map(samples.map((s) => [s.property.id, s])) };
    worlds.set(size, w);
  }
  return w;
}

export type Reviews = Record<string, Review>;

const listed = (p: Property) => p.status === "changed" || p.status === "unsure";

/** A card; in a list of some kinds its sentence, size, sureness and place to look are about those findings only. */
export function cardOf(p: Property, reviews: Reviews, kinds: string[] = []): Card {
  const mine = kinds.length ? p.findings.filter((f) => kinds.includes(f.kind)) : [];
  if (mine.length && mine.length < p.findings.length) {
    const areas = mine.map((f) => f.area_sqft).filter((a): a is number => a !== null);
    const xs = mine.flatMap((f) => (f.shape ?? []).map((q) => q[0]));
    const ys = mine.flatMap((f) => (f.shape ?? []).map((q) => q[1]));
    const confidence = Math.max(...mine.map((f) => f.confidence));
    return {
      ...cardOf(p, reviews),
      status: mine.some((f) => f.level === "likely") ? "changed" : "unsure",
      summary: mine.map((f) => f.summary).join(" "),
      confidence,
      confidence_label: confidenceLabel(confidence),
      area_sqft: areas.length ? areas.reduce((a, b) => a + b, 0) : null,
      focus: xs.length
        ? {
            x: Math.min(...xs),
            y: Math.min(...ys),
            w: Math.max(...xs) - Math.min(...xs),
            h: Math.max(...ys) - Math.min(...ys),
          }
        : p.focus,
    };
  }
  return {
    id: p.id,
    address: p.address,
    village: p.village,
    town: p.town,
    lon: p.lon,
    lat: p.lat,
    status: p.status,
    summary: p.summary,
    confidence: p.confidence,
    confidence_label: p.confidence_label,
    kinds: p.kinds,
    area_sqft: p.area_sqft,
    before_url: p.before_url,
    after_url: p.after_url,
    focus: p.focus,
    review: reviews[p.id] ?? null,
  };
}

export function matching(w: World, f: Filters, reviews: Reviews): Property[] {
  const townName = f.town_id === null ? null : (TOWNS.find((t) => t.id === f.town_id)?.name ?? "?");
  const out = w.samples
    .map((s) => s.property)
    .filter(listed)
    .filter((p) => !f.kinds.length || p.kinds.some((k) => f.kinds.includes(k)))
    .filter((p) => townName === null || p.town === townName)
    .filter((p) => !f.village || p.village === f.village)
    .filter((p) => f.min_area === null || (p.area_sqft ?? 0) >= f.min_area)
    .filter((p) => f.max_area === null || (p.area_sqft !== null && p.area_sqft <= f.max_area))
    .filter((p) => f.level !== "likely" || p.status === "changed")
    .filter(
      (p) =>
        !f.review ||
        (f.review === "none"
          ? !reviews[p.id]
          : f.review === "reviewed"
            ? !!reviews[p.id]
            : reviews[p.id]?.status === f.review),
    );
  const rank = (p: Property) => (p.status === "changed" ? 1 : 0);
  if (f.sort === "address") out.sort((a, b) => a.address.localeCompare(b.address, "en", { numeric: true }));
  else if (f.sort === "size") out.sort((a, b) => (b.area_sqft ?? -1) - (a.area_sqft ?? -1));
  else out.sort((a, b) => rank(b) - rank(a) || b.confidence - a.confidence || (b.area_sqft ?? 0) - (a.area_sqft ?? 0));
  return out;
}

/** How much of the list's place is checked. Yarmouth Port has one sample, not checked: a place not reached yet. */
export function coverageOf(w: World, f: Filters): { checked: number; spot_checked: number; parcels: number } {
  const townName = f.town_id === null ? null : (TOWNS.find((t) => t.id === f.town_id)?.name ?? "?");
  const there = w.samples
    .map((s) => s.property)
    .filter((p) => (townName === null || p.town === townName) && (!f.village || p.village === f.village));
  // as if the release held many more parcels than the sample shows, a part of them checked
  const spot = there.filter((p) => p.checked.whole === false).length;
  const checked = there.filter((p) => p.status !== "not_checked").length - spot;
  return { checked: checked * 163, spot_checked: spot * 46, parcels: Math.max(there.length, 1) * 571 };
}

export function listOf(w: World, f: Filters, reviews: Reviews, offset = 0, limit = 50): List {
  const all = matching(w, f, reviews);
  const end = Math.min(all.length, offset + limit);
  return {
    total: all.length,
    likely: all.filter((p) => p.status === "changed").length,
    items: all.slice(offset, end).map((p) => cardOf(p, reviews, f.kinds)),
    coverage: coverageOf(w, f),
    next_offset: end < all.length ? end : null,
  };
}

export function pointsOf(w: World, f: Filters, reviews: Reviews): ChangePoints {
  return {
    type: "FeatureCollection",
    features: matching(w, f, reviews).map((p) => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [p.lon, p.lat] },
      properties: {
        id: p.id,
        status: p.status,
        address: p.address,
        kinds: p.kinds,
        confidence: p.confidence,
        area_sqft: p.area_sqft,
        review: reviews[p.id]?.status ?? null,
      },
    })),
  };
}

const KIND_WORDS: [RegExp, string, string][] = [
  [/\bpools?\b/, "pool", "Pools"],
  [/\b(decks?|porch(es)?|patios?)\b/, "deck", "Decks, porches and patios"],
  [/\b(garages?|sheds?|barns?|outbuildings?)\b/, "outbuilding", "Garages and outbuildings"],
  [/\badditions?\b/, "addition", "Additions"],
  [/\bsolar\b/, "solar", "Solar panels"],
  [/\b(driveways?|paving|paved)\b/, "paving", "Driveways and paving"],
  [/\b(docks?|piers?)\b/, "dock", "Docks and piers"],
  [/\b(demolitions?|demolished|removed|torn down)\b/, "demolition", "Buildings removed"],
  [/\b(construction|site work|foundations?)\b/, "site_work", "Construction under way"],
  [/\bnew (houses?|homes?|buildings?)\b/, "new_building", "New buildings"],
];

/** A question in words to filters, the way the real API's planner would, only much simpler. */
export function understand(q: string): { query: Filters; words: string; understood: boolean } {
  const text = q.toLowerCase();
  const query: Filters = {
    kinds: [],
    town_id: null,
    village: null,
    min_area: null,
    max_area: null,
    level: null,
    review: null,
    sort: "best",
  };
  const names: string[] = [];
  for (const [re, kind, name] of KIND_WORDS)
    if (re.test(text)) {
      query.kinds.push(kind);
      names.push(name);
    }
  let place: string | null = null;
  // The longest name first, so "West Barnstable" is not read as the town "Barnstable".
  const village = [...VILLAGES]
    .sort((a, b) => b[0].length - a[0].length)
    .find((v) => text.includes(v[0].toLowerCase()));
  const town = TOWNS.find((t) => text.includes(t.name.toLowerCase()));
  if (village && !(town && village[0] === town.name)) {
    query.village = village[0];
    query.town_id = TOWNS[village[1]].id;
    place = village[0];
  } else if (town) {
    query.town_id = town.id;
    place = town.name;
  }
  const big = /\b(biggest|largest|big|large)\b/.test(text);
  if (big) query.sort = "size";
  const over = text.match(/\b(?:over|above|more than|at least)\s+([\d,]+)\s*(?:sq|square)/);
  if (over) query.min_area = parseInt(over[1].replace(/,/g, ""), 10);
  const understood = names.length > 0 || place !== null || big || over !== null;
  let words = names.length ? names.join(" and ") : "All changes";
  if (big) words = names.length ? `Biggest ${words.toLowerCase()}` : "Biggest changes";
  if (place) words += ` in ${place}`;
  if (query.min_area) words += `, over ${query.min_area.toLocaleString("en-US")} sq ft`;
  return { query, words, understood };
}

export function searchOf(w: World, q: string, reviews: Reviews): SearchResult {
  const u = understand(q);
  return { ...u, source: u.understood ? "rules" : "none", ...listOf(w, u.query, reviews) };
}

function near(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1 || a.length < 5) return false;
  let i = 0;
  let j = 0;
  let edits = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      i++;
      j++;
      continue;
    }
    if (++edits > 1) return false;
    if (a.length > b.length) i++;
    else if (a.length < b.length) j++;
    else {
      i++;
      j++;
    }
  }
  return true;
}

export function suggestOf(w: World, q: string, limit = 8): Suggestion[] {
  const tokens = normalise(q).split(" ").filter(Boolean);
  if (!tokens.length) return [];
  const hasNumber = /^\d+$/.test(tokens[0]);
  const number = hasNumber ? parseInt(tokens[0], 10) : null;
  const words = hasNumber ? tokens.slice(1) : tokens;
  const scored: { s: Sample; match: "exact" | "close" | "nearby"; rank: number }[] = [];
  for (const s of w.samples) {
    const have = s.search.split(" ").filter((x) => !/^\d+$/.test(x));
    const prefix = words.every((t) => have.some((h) => h.startsWith(t)));
    const fuzzy = prefix || words.every((t) => have.some((h) => h.startsWith(t) || near(h, t)));
    if (!fuzzy) continue;
    if (number === null) scored.push({ s, match: prefix ? "exact" : "close", rank: prefix ? 0 : 1 });
    else if (s.number === number) scored.push({ s, match: prefix ? "exact" : "close", rank: prefix ? 0 : 1 });
    else if (String(s.number).startsWith(tokens[0]) && !words.length) scored.push({ s, match: "exact", rank: 0.5 });
    else if (words.length) scored.push({ s, match: "nearby", rank: 2 + Math.abs(s.number - number) / 10000 });
  }
  scored.sort((a, b) => a.rank - b.rank || a.s.number - b.s.number);
  return scored.slice(0, limit).map(({ s, match }) => ({
    id: s.property.id,
    address: s.property.address,
    village: s.property.village,
    town: s.property.town,
    lon: s.property.lon,
    lat: s.property.lat,
    match,
  }));
}

export function atOf(w: World, lon: number, lat: number, reviews: Reviews = {}): Card[] {
  let best: Sample | null = null;
  let bestD = Infinity;
  for (const s of w.samples) {
    const dx = (s.property.lon - lon) * Math.cos((lat * Math.PI) / 180) * 111_320;
    const dy = (s.property.lat - lat) * 110_540;
    const d = Math.hypot(dx, dy);
    if (d < bestD) {
      bestD = d;
      best = s;
    }
  }
  if (!best || bestD > 60) return [];
  return [cardOf(best.property, reviews)];
}

export function metaOf(w: World): Meta {
  const props = w.samples.map((s) => s.property);
  const counts = new Map<string, number>();
  for (const p of props.filter(listed)) for (const k of p.kinds) counts.set(k, (counts.get(k) ?? 0) + 1);
  return {
    release: RELEASE,
    before: { year: 2023, label: "Spring 2023" },
    after: { year: 2025, label: "Spring 2025" },
    attribution: ATTRIBUTION,
    towns: TOWNS.map((t, i) => {
      const mine = props.filter((p) => p.town === t.name);
      const vs = VILLAGES.filter((v) => v[1] === i);
      return {
        id: t.id,
        name: t.name,
        fy: t.fy,
        parcels: mine.length,
        checked: mine.filter((p) => p.status !== "not_checked" && p.checked.whole !== false).length,
        spot_checked: mine.filter((p) => p.checked.whole === false).length,
        changed: mine.filter((p) => p.status === "changed").length,
        unsure: mine.filter((p) => p.status === "unsure").length,
        bbox: [
          Math.min(...vs.map((v) => v[2])) - 0.03,
          Math.min(...vs.map((v) => v[3])) - 0.02,
          Math.max(...vs.map((v) => v[2])) + 0.03,
          Math.max(...vs.map((v) => v[3])) + 0.02,
        ],
        villages: vs.map((v) => v[0]),
      };
    }),
    kinds: [...counts].map(([kind, count]) => ({ kind, label: KIND_LABELS[kind] ?? kind, count })),
  };
}

const cell = (v: string | number | null | undefined) => {
  const s = v === null || v === undefined ? "" : String(v);
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

export function csvOf(w: World, f: Filters, reviews: Reviews): string {
  const head = "id,address,village,town,status,confidence,kinds,area_sqft,summary,fy,total_val,review,note";
  const rows = matching(w, f, reviews).map((p) =>
    [
      p.id,
      p.address,
      p.village,
      p.town,
      p.status,
      p.confidence,
      p.kinds.join(" "),
      p.area_sqft,
      p.summary,
      p.record.fy,
      p.record.total_val,
      reviews[p.id]?.status,
      reviews[p.id]?.note,
    ]
      .map(cell)
      .join(","),
  );
  return [head, ...rows].join("\n") + "\n";
}
