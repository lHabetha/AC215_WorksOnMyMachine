// Paints a Scene as a picture that reads like an aerial photo, for the mock backend only (browser, OffscreenCanvas).
// "before" and "after" share the ground; the light, the grass and the changes differ. Every picture is stamped
// "Sample picture" so nobody takes it for MassGIS imagery.
import { rng, type Box, type Change, type Scene } from "./scene";

type Ctx = OffscreenCanvasRenderingContext2D;
export type Year = "before" | "after";

const ROOFS = ["#6f6a66", "#57585c", "#7d6a58", "#4e5257", "#8a857c", "#665c55"];

function rect(g: Ctx, b: Box, fill: string) {
  g.fillStyle = fill;
  g.fillRect(b.x, b.y, b.w, b.h);
}

function shade(hex: string, by: number): string {
  const n = parseInt(hex.slice(1), 16);
  const ch = (s: number) => Math.max(0, Math.min(255, Math.round(((n >> s) & 255) * by)));
  return `rgb(${ch(16)},${ch(8)},${ch(0)})`;
}

function roof(g: Ctx, b: Box, color: string, sun: [number, number], lift = 1) {
  g.fillStyle = "rgba(10,14,12,0.42)";
  g.fillRect(b.x + sun[0] * lift, b.y + sun[1] * lift, b.w, b.h);
  const wide = b.w >= b.h;
  g.fillStyle = shade(color, 1.12);
  g.fillRect(b.x, b.y, wide ? b.w : b.w / 2, wide ? b.h / 2 : b.h);
  g.fillStyle = shade(color, 0.86);
  if (wide) g.fillRect(b.x, b.y + b.h / 2, b.w, b.h / 2);
  else g.fillRect(b.x + b.w / 2, b.y, b.w / 2, b.h);
  g.strokeStyle = "rgba(255,255,255,0.18)";
  g.lineWidth = 0.5;
  g.strokeRect(b.x, b.y, b.w, b.h);
}

function tree(g: Ctx, x: number, y: number, r: number, evergreen: boolean, sun: [number, number], year: Year) {
  g.fillStyle = "rgba(8,12,10,0.34)";
  g.beginPath();
  g.arc(x + sun[0] * 1.4, y + sun[1] * 1.4, r * 0.95, 0, Math.PI * 2);
  g.fill();
  const rnd = rng(Math.round(x * 31 + y * 17 + r * 7));
  const lobes = 9;
  for (let i = 0; i < lobes; i++) {
    const a = rnd() * Math.PI * 2;
    const d = rnd() * r * 0.5;
    const light = 20 + rnd() * 14 + (year === "after" ? 3 : 0);
    g.fillStyle = evergreen
      ? `hsla(128, 24%, ${light - 4}%, 0.95)`
      : `hsla(${48 + rnd() * 30}, 14%, ${light + 8}%, 0.8)`;
    g.beginPath();
    g.arc(x + Math.cos(a) * d, y + Math.sin(a) * d, r * (0.45 + rnd() * 0.3), 0, Math.PI * 2);
    g.fill();
  }
}

function change(g: Ctx, s: Scene, c: Change, sun: [number, number]) {
  const b = c.box;
  switch (c.kind) {
    case "pool": {
      const pad = 3.5;
      g.fillStyle = "#b9b4a8";
      g.beginPath();
      if (c.round) g.arc(b.x + b.w / 2, b.y + b.h / 2, b.w / 2 + 1.5, 0, Math.PI * 2);
      else g.roundRect(b.x - pad, b.y - pad, b.w + 2 * pad, b.h + 2 * pad, 2);
      g.fill();
      g.fillStyle = c.level === "possible" ? "#3d6f7c" : "#2f9fc4";
      g.beginPath();
      if (c.round) g.arc(b.x + b.w / 2, b.y + b.h / 2, b.w / 2, 0, Math.PI * 2);
      else g.roundRect(b.x, b.y, b.w, b.h, 2.5);
      g.fill();
      g.fillStyle = "rgba(255,255,255,0.16)";
      g.beginPath();
      g.ellipse(b.x + b.w * 0.35, b.y + b.h * 0.4, b.w * 0.2, b.h * 0.14, 0, 0, Math.PI * 2);
      g.fill();
      break;
    }
    case "deck": {
      if (c.around) {
        rect(g, b, "#c2bcae"); // pavers; the pool is painted over it
        break;
      }
      rect(g, b, "#9c8263");
      g.strokeStyle = "rgba(60,44,30,0.35)";
      g.lineWidth = 0.3;
      for (let y = b.y + 1.2; y < b.y + b.h; y += 1.2) {
        g.beginPath();
        g.moveTo(b.x, y);
        g.lineTo(b.x + b.w, y);
        g.stroke();
      }
      break;
    }
    case "addition":
    case "outbuilding":
    case "new_building":
      if (c.kind !== "new_building") roof(g, b, ROOFS[(s.seed + 2) % ROOFS.length], sun, 0.7);
      break;
    case "solar": {
      g.fillStyle = "#1b2740";
      const cols = Math.max(2, Math.floor(b.w / 3.6));
      const rows = Math.max(1, Math.floor(b.h / 5.6));
      for (let i = 0; i < cols; i++) for (let j = 0; j < rows; j++) g.fillRect(b.x + i * 3.6, b.y + j * 5.6, 3.3, 5.3);
      break;
    }
    case "paving":
      rect(g, b, "#77777a");
      break;
    case "dock":
      rect(g, b, "#a3927a");
      rect(g, { x: b.x - 5, y: b.y, w: b.w + 10, h: 7 }, "#a3927a");
      break;
    case "seawall":
      rect(g, b, "#a9a59c");
      break;
    case "site_work": {
      rect(g, b, "#9a8669");
      g.strokeStyle = "#c9c5bb";
      g.lineWidth = 1.4;
      g.strokeRect(b.x + b.w * 0.25, b.y + b.h * 0.3, b.w * 0.5, b.h * 0.4);
      break;
    }
    default:
      rect(g, b, "#8f8a80");
  }
}

function paint(g: Ctx, s: Scene, year: Year, px: number) {
  const after = year === "after";
  const sun: [number, number] = after ? [3.2, -5.2] : [4.6, -3.6];
  const far = s.widthFt * 1.5;
  g.fillStyle = after ? "hsl(92, 24%, 31%)" : "hsl(74, 20%, 33%)";
  g.fillRect(0, 0, px, px);
  g.translate(px / 2, px / 2);
  g.scale(px / s.widthFt, px / s.widthFt);
  g.rotate(s.rot);
  g.translate(-s.cx, -s.cy);

  const mottle = rng(s.seed + 11);
  for (let i = 0; i < 260; i++) {
    const hue = (after ? 86 : 68) + mottle() * 26;
    g.fillStyle = `hsla(${hue}, ${16 + mottle() * 14}%, ${24 + mottle() * 16}%, 0.28)`;
    g.beginPath();
    g.ellipse(
      (mottle() - 0.5) * far,
      (mottle() - 0.5) * far,
      6 + mottle() * 26,
      4 + mottle() * 16,
      mottle() * 3,
      0,
      Math.PI * 2,
    );
    g.fill();
  }

  if (s.water) {
    rect(g, { x: -far, y: -far, w: 2 * far, h: far + s.lot.y + 14 }, after ? "#27434c" : "#2b4750");
    rect(g, { x: -far, y: s.lot.y + 10, w: 2 * far, h: 6 }, "#b3a98c");
  }

  rect(g, { x: -far, y: s.roadY - 5, w: 2 * far, h: 34 }, "#8d8f86");
  rect(g, { x: -far, y: s.roadY, w: 2 * far, h: 24 }, "#4d5054");

  s.neighbours.forEach((n, i) => {
    rect(g, { x: n.x + n.w + 2, y: n.y + 4, w: 10, h: n.y < s.roadY ? s.roadY - n.y : 6 }, "#6c6d6f");
    roof(g, n, ROOFS[(s.seed + i) % ROOFS.length], sun);
  });

  const built = after ? s.house : s.houseBefore;
  if (s.drive && built) rect(g, s.drive, "#6a6b6e");
  // a patio around a pool lies under it
  for (const c of [...s.changes].sort((a, b) => Number(!!b.around) - Number(!!a.around))) {
    const gone = c.kind === "demolition";
    if (gone && !after) roof(g, c.box, ROOFS[(s.seed + 3) % ROOFS.length], sun, 0.7);
    if (gone && after) rect(g, c.box, "#8b7b62");
    if (!gone && after && c.kind !== "solar") change(g, s, c, sun);
  }
  if (built) roof(g, built, ROOFS[s.seed % ROOFS.length], sun);
  if (after) for (const c of s.changes) if (c.kind === "solar") change(g, s, c, sun);

  // A lot that was empty in 2023 was wooded.
  if (!s.houseBefore && !after) {
    const wood = rng(s.seed + 5);
    for (let i = 0; i < Math.round((s.lot.w * s.lot.h) / 260); i++)
      tree(g, s.lot.x + wood() * s.lot.w, s.lot.y + wood() * s.lot.h, 7 + wood() * 8, wood() < 0.5, sun, year);
  }
  for (const t of s.trees) tree(g, t.x, t.y, after ? t.r * 1.04 : t.r, t.evergreen, sun, year);
  // A possible finding is half under a tree in the newer photo: that is why it is only "possible".
  if (after)
    for (const c of s.changes)
      if (c.level === "possible") tree(g, c.box.x + c.box.w * 0.85, c.box.y + c.box.h * 0.2, 9, false, sun, year);
  g.resetTransform();
}

/** One mock photo as a JPEG. */
export async function paintPhoto(s: Scene, year: Year, px = 1024): Promise<Blob> {
  // Painted at two thirds of the size and enlarged: quick, and it takes the hard vector edge off like a lens does.
  const small = Math.round(px * 0.66);
  const sharp = new OffscreenCanvas(small, small);
  paint(sharp.getContext("2d")!, s, year, small);
  const out = new OffscreenCanvas(px, px);
  const g = out.getContext("2d")!;
  g.imageSmoothingEnabled = true;
  g.imageSmoothingQuality = "high";
  g.drawImage(sharp, 0, 0, px, px);
  // Film grain from one small noise tile, repeated: fast enough to paint a list of photos without a pause.
  const noise = new Int8Array(4096);
  const grain = rng(s.seed * 7 + (year === "after" ? 1 : 0));
  for (let i = 0; i < noise.length; i++) noise[i] = Math.round((grain() - 0.5) * 22);
  const img = g.getImageData(0, 0, px, px);
  const d = img.data;
  for (let i = 0, j = 0; i < d.length; i += 4, j = (j + 1) & 4095) {
    const n = noise[(j * 31 + (i >> 9)) & 4095];
    d[i] += n;
    d[i + 1] += n;
    d[i + 2] += n;
  }
  g.putImageData(img, 0, 0);
  g.font = `${Math.round(px / 64)}px sans-serif`;
  g.fillStyle = "rgba(255,255,255,0.6)";
  g.textAlign = "center";
  g.fillText("Sample picture, not a real photo", px / 2, px - px / 40);
  return out.convertToBlob({ type: "image/jpeg", quality: 0.86 });
}
