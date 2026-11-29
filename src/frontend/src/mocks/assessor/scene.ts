// A made-up house lot seen from above, for the mock backend only: the same scene gives the parcel outline, the
// finding shapes and (paint.ts) both "photos", so the lines always sit on the picture. Nothing here is real ground.
// Lengths are in feet in the lot's own frame: x to the right, y towards the road, origin at the lot's centre.

export type Ring = [number, number][];
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}
export interface Tree {
  x: number;
  y: number;
  r: number;
  evergreen: boolean;
}
export type ChangeKind =
  | "new_building"
  | "addition"
  | "outbuilding"
  | "pool"
  | "deck"
  | "solar"
  | "paving"
  | "dock"
  | "demolition"
  | "site_work"
  | "other"
  | "seawall"; // not in the contract's list on purpose: clients must cope with a kind they do not know
export interface ChangeSpec {
  kind: ChangeKind;
  level: "likely" | "possible";
  round?: boolean; // an above-ground pool
  big?: boolean;
  around?: boolean; // a patio that surrounds the pool before it
  noShape?: boolean; // the finding has no outline (shape: null)
}
export interface Change extends ChangeSpec {
  box: Box;
  areaSqft: number;
}
export interface LotSpec {
  seed: number;
  width: number; // frontage, feet
  depth: number;
  changes: ChangeSpec[];
}
export interface Scene {
  seed: number;
  widthFt: number; // ground width (and height) of the picture
  rot: number; // radians
  cx: number; // the lot-frame point in the middle of the picture
  cy: number;
  lot: Box;
  roadY: number;
  water: boolean; // the lot backs onto water
  house: Box | null; // in the 2025 photo
  houseBefore: Box | null; // in the 2023 photo
  drive: Box | null;
  neighbours: Box[];
  trees: Tree[];
  changes: Change[];
}

export function rng(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const inside = (b: Box, x: number, y: number, m = 0) =>
  x > b.x - m && x < b.x + b.w + m && y > b.y - m && y < b.y + b.h + m;

export function buildScene(spec: LotSpec): Scene {
  const r = rng(spec.seed);
  const between = (lo: number, hi: number) => lo + (hi - lo) * r();
  const W = spec.width;
  const D = spec.depth;
  const lot: Box = { x: -W / 2, y: -D / 2, w: W, h: D };
  const widthFt = Math.max(130, Math.max(W, D) * 1.45 + 40);
  const rot = W > 300 ? between(-0.04, 0.04) : between(-0.3, 0.3);
  const roadY = D / 2 + 9;
  const kinds = spec.changes.map((c) => c.kind);
  const water = kinds.includes("dock") || kinds.includes("seawall");

  const hw = Math.min(W * 0.62, between(34, 46));
  const hd = Math.min(D * 0.5, between(24, 30));
  const setback = Math.min(26, D * 0.16);
  const base: Box = { x: -hw / 2 - Math.min(W * 0.1, 8), y: D / 2 - setback - hd, w: hw, h: hd };
  const newBuild = kinds.includes("new_building");
  const siteWork = kinds.includes("site_work");
  const emptyLot = newBuild || siteWork;
  const drive: Box | null =
    W < 34 || siteWork ? null : { x: base.x + base.w + 3, y: base.y + 4, w: Math.min(11, W * 0.2), h: roadY - base.y };

  const yardTop = lot.y + (water ? 26 : 8);
  const yardBottom = base.y - 8;
  const changes: Change[] = [];
  let slot = 0; // back-yard things go side by side, left to right
  for (const c of spec.changes) {
    let box: Box;
    switch (c.kind) {
      case "pool": {
        const w = c.round ? between(17, 23) : c.big ? 40 : between(28, 34);
        const h = c.round ? w : c.big ? 20 : between(14, 17);
        box = { x: lot.x + 12 + slot * (w + 14), y: Math.max(yardTop, yardBottom - h - between(8, 22)), w, h };
        slot++;
        break;
      }
      case "deck": {
        const pool = changes.findLast((x) => x.kind === "pool");
        if (c.around && pool) {
          box = { x: pool.box.x - 7, y: pool.box.y - 7, w: pool.box.w + 14, h: pool.box.h + 14 };
          break;
        }
        const w = between(16, 24);
        const h = between(10, 14);
        box = { x: base.x + between(2, base.w - w - 2), y: base.y - h, w, h };
        break;
      }
      case "addition": {
        const w = c.big ? between(22, 28) : between(14, 18);
        const h = c.big ? between(20, 24) : between(12, 16);
        box = { x: base.x - w, y: base.y + base.h - h - 2, w, h };
        break;
      }
      case "outbuilding":
      case "demolition": {
        const w = c.big ? 24 : between(10, 14);
        const h = c.big ? 24 : between(12, 16);
        box = { x: lot.x + W - w - 8, y: Math.max(yardTop, yardBottom - h - between(4, 30)), w, h };
        break;
      }
      case "solar":
        box = { x: base.x + 4, y: base.y + base.h / 2 + 1.5, w: base.w * between(0.45, 0.7), h: base.h / 2 - 4 };
        break;
      case "paving": {
        const w = between(12, 18);
        box = drive
          ? { x: drive.x + drive.w, y: drive.y + 6, w, h: between(22, 32) }
          : { x: lot.x + 4, y: lot.y + D - 30, w, h: 24 };
        break;
      }
      case "dock":
        box = { x: between(-W / 4, W / 4), y: lot.y - between(34, 52), w: 6, h: between(60, 84) };
        break;
      case "seawall":
        box = { x: lot.x + 2, y: lot.y + 14, w: W - 4, h: 4 };
        break;
      case "site_work":
        box = { x: lot.x + W * 0.14, y: lot.y + D * 0.22, w: W * 0.72, h: D * 0.6 };
        break;
      case "new_building":
        box = { ...base };
        break;
      default: {
        const w = between(14, 20);
        box = { x: lot.x + 10 + slot * 30, y: Math.max(yardTop, yardBottom - 26), w, h: between(10, 14) };
        slot++;
      }
    }
    const areaSqft = c.round ? Math.PI * (box.w / 2) ** 2 : box.w * box.h;
    changes.push({ ...c, box, areaSqft });
  }

  const neighbours: Box[] = [];
  const far = widthFt;
  for (let x = lot.x - 16; x > -far; x -= between(70, 95)) {
    neighbours.push({ x: x - between(36, 44), y: base.y + between(-10, 6), w: between(32, 42), h: between(24, 30) });
  }
  for (let x = lot.x + W + 16; x < far; x += between(70, 95)) {
    neighbours.push({ x: x + between(4, 10), y: base.y + between(-10, 6), w: between(32, 42), h: between(24, 30) });
  }
  for (let x = -far; x < far; x += between(72, 100)) {
    neighbours.push({ x, y: roadY + 24 + between(16, 26), w: between(32, 42), h: between(24, 30) });
    if (!water) neighbours.push({ x: x + 20, y: lot.y - between(60, 80), w: between(32, 42), h: between(24, 30) });
  }

  const blocked = [base, ...(drive ? [drive] : []), ...changes.map((c) => c.box), ...neighbours];
  const trees: Tree[] = [];
  const count = Math.round((widthFt * widthFt) / 1500);
  for (let i = 0; i < count * 3 && trees.length < count; i++) {
    const x = between(-far * 0.75, far * 0.75);
    const y = between(-far * 0.75, far * 0.75);
    const rad = between(6, 15);
    if (y > roadY - rad - 2 && y < roadY + 24 + rad) continue; // the road
    if (water && y < lot.y + 14 + rad) continue;
    if (emptyLot && inside(lot, x, y, rad)) continue; // placed apart, below
    if (blocked.some((b) => inside(b, x, y, rad * 0.8))) continue;
    trees.push({ x, y, r: rad, evergreen: r() < 0.3 });
  }

  return {
    seed: spec.seed,
    widthFt,
    rot,
    cx: 0,
    cy: 0,
    lot,
    roadY,
    water,
    house: siteWork ? null : base,
    houseBefore: emptyLot ? null : base,
    drive,
    neighbours,
    trees,
    changes,
  };
}

/** A point of the lot frame as picture fractions (0..1, y down). */
export function toFraction(s: Scene, x: number, y: number): [number, number] {
  const c = Math.cos(s.rot);
  const n = Math.sin(s.rot);
  const dx = x - s.cx;
  const dy = y - s.cy;
  return [0.5 + (dx * c - dy * n) / s.widthFt, 0.5 + (dx * n + dy * c) / s.widthFt];
}

const round5 = (n: number) => Math.round(n * 1e5) / 1e5;

export function boxRing(s: Scene, b: Box): Ring {
  const pts: [number, number][] = [
    [b.x, b.y],
    [b.x + b.w, b.y],
    [b.x + b.w, b.y + b.h],
    [b.x, b.y + b.h],
  ];
  return pts.map(([x, y]) => toFraction(s, x, y).map(round5) as [number, number]);
}

export function changeRing(s: Scene, c: Change): Ring {
  if (!c.round) return boxRing(s, c.box);
  const cx = c.box.x + c.box.w / 2;
  const cy = c.box.y + c.box.h / 2;
  return Array.from({ length: 20 }, (_, i) => {
    const a = (i / 20) * Math.PI * 2;
    return toFraction(s, cx + (Math.cos(a) * c.box.w) / 2, cy + (Math.sin(a) * c.box.w) / 2).map(round5) as [
      number,
      number,
    ];
  });
}

/** The lot's corners as longitude and latitude around a centre, for the parcel line on the map. */
export function lotLonLat(s: Scene, lon: number, lat: number): Ring {
  const perLat = 364_000; // feet per degree of latitude, near enough for a mock
  const perLon = perLat * Math.cos((lat * Math.PI) / 180);
  const ring = boxRing(s, s.lot).map(([u, v]) => {
    const east = (u - 0.5) * s.widthFt;
    const south = (v - 0.5) * s.widthFt;
    return [+(lon + east / perLon).toFixed(7), +(lat - south / perLat).toFixed(7)] as [number, number];
  });
  return [...ring, ring[0]];
}
