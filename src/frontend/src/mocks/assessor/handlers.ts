// The mock backend for assessor mode (docs/assessor/CONTRACT.md), in the browser only and only in mock mode.
// sessionStorage "eg.mock.assessor" picks a case to try: empty | one | many (5,000 changes) | offline | error |
// norelease (503) | slow | photofail. Reviews are kept for the tab.
import { delay, http, HttpResponse, type HttpHandler, type HttpResponseResolver } from "msw";
import { NO_FILTERS, type Filters, type Review, type ReviewFilter, type Sort } from "../../assessor/api";
import {
  atOf,
  csvOf,
  listOf,
  metaOf,
  pointsOf,
  searchOf,
  suggestOf,
  world,
  type Reviews,
  type WorldSize,
} from "./data";
import type { Year } from "./paint";
import type { Scene } from "./scene";

const BASE = "/api/v1/assessor";
const KEY = "eg.mock.assessor";

const scenario = () => {
  try {
    return sessionStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
};
function reviews(): Reviews {
  try {
    return JSON.parse(sessionStorage.getItem(`${KEY}.reviews`) ?? "{}") as Reviews;
  } catch {
    return {};
  }
}
function saveReviews(r: Reviews) {
  try {
    sessionStorage.setItem(`${KEY}.reviews`, JSON.stringify(r));
  } catch {
    // without storage the mock forgets on reload
  }
}

const size = (): WorldSize => {
  const s = scenario();
  return s === "empty" || s === "one" || s === "many" ? s : "normal";
};
const fail = (status: number, code: string, message: string) =>
  HttpResponse.json({ error: { code, message, retry_after_s: null, details: {} } }, { status });

function filtersOf(url: URL): Filters {
  const p = url.searchParams;
  const num = (k: string) => (p.get(k) ? Number(p.get(k)) : null);
  return {
    ...NO_FILTERS,
    kinds: (p.get("kinds") ?? "").split(",").filter(Boolean),
    town_id: num("town_id"),
    village: p.get("village"),
    min_area: num("min_area"),
    max_area: num("max_area"),
    level: p.get("level") === "likely" ? "likely" : null,
    review: (p.get("review") as ReviewFilter | null) || null,
    sort: (p.get("sort") as Sort | null) ?? "best",
  };
}

const photos = new Map<string, Promise<Blob | null>>();
const painters: Worker[] = [];
let asked = 0;
const waiting = new Map<number, (blob: Blob | null) => void>();
/** One mock photo, painted in one of a few workers. */
function paint(scene: Scene, year: Year): Promise<Blob | null> {
  if (!painters.length) {
    const n = Math.max(1, Math.min(4, (navigator.hardwareConcurrency || 2) - 1));
    for (let i = 0; i < n; i++) {
      const w = new Worker(new URL("./paint.worker.ts", import.meta.url), { type: "module" });
      w.addEventListener("message", (e: MessageEvent<{ id: number; blob: Blob | null }>) => {
        waiting.get(e.data.id)?.(e.data.blob);
        waiting.delete(e.data.id);
      });
      painters.push(w);
    }
  }
  const id = ++asked;
  return new Promise((resolve) => {
    waiting.set(id, resolve);
    painters[id % painters.length].postMessage({ id, scene, year });
  });
}

type Guard = (resolver: HttpResponseResolver) => HttpResponseResolver;

export function assessorHandlers(guard: Guard): HttpHandler[] {
  /** The session check, then the case being tried. */
  const api = (resolver: HttpResponseResolver): HttpResponseResolver =>
    guard(async (info) => {
      const s = scenario();
      if (s === "offline") return HttpResponse.error();
      if (s === "norelease") return fail(503, "assessor_unavailable", "Assessor mode is not set up on this server.");
      if (s === "error" && !info.request.url.includes("/meta")) return fail(500, "internal", "Something broke.");
      await delay(s === "slow" ? 900 : 90);
      return resolver(info);
    });

  return [
    http.get(
      `${BASE}/meta`,
      api(() => HttpResponse.json(metaOf(world(size())))),
    ),
    http.get(
      `${BASE}/suggest`,
      api(({ request }) => {
        const p = new URL(request.url).searchParams;
        return HttpResponse.json({ items: suggestOf(world(size()), p.get("q") ?? "", Number(p.get("limit") ?? 8)) });
      }),
    ),
    http.get(
      `${BASE}/properties/:id`,
      api(({ params }) => {
        const s = world(size()).byId.get(String(params.id));
        if (!s) return fail(404, "not_found", "No such property.");
        return HttpResponse.json({ ...s.property, review: reviews()[s.property.id] ?? null });
      }),
    ),
    http.post(
      `${BASE}/properties/:id/ai-check`,
      api(async ({ params }) => {
        const s = world(size()).byId.get(String(params.id));
        if (!s) return fail(404, "not_found", "No such property.");
        await delay(1500);
        return HttpResponse.json({
          verdict: "change",
          summary: "A new in-ground pool behind the house and a larger patio. (Mock answer: no AI was asked.)",
          changes: [
            { kind: "pool", label: "Pool", what: "in-ground pool behind the house", sure: true, view: 0 },
            { kind: "deck", label: "Deck, porch or patio", what: "patio grew toward the pool", sure: false, view: 0 },
          ],
          model: "mock",
          at: new Date().toISOString(),
          views: 1,
        });
      }),
    ),
    http.put(
      `${BASE}/properties/:id/review`,
      api(async ({ params, request }) => {
        const id = String(params.id);
        const body = (await request.json()) as { status: Review["status"] | null; note?: string };
        const all = reviews();
        if (body.status === null) {
          delete all[id];
          saveReviews(all);
          return HttpResponse.json(null);
        }
        const review: Review = {
          status: body.status,
          note: body.note ?? "",
          by: "Dev",
          at: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
        };
        all[id] = review;
        saveReviews(all);
        return HttpResponse.json(review);
      }),
    ),
    http.get(
      `${BASE}/at`,
      api(({ request }) => {
        const p = new URL(request.url).searchParams;
        return HttpResponse.json({ items: atOf(world(size()), Number(p.get("lon")), Number(p.get("lat")), reviews()) });
      }),
    ),
    http.get(
      `${BASE}/search`,
      api(({ request }) =>
        HttpResponse.json(searchOf(world(size()), new URL(request.url).searchParams.get("q") ?? "", reviews())),
      ),
    ),
    http.get(
      `${BASE}/changes`,
      api(({ request }) => {
        const url = new URL(request.url);
        const offset = Number(url.searchParams.get("offset") ?? 0);
        const limit = Number(url.searchParams.get("limit") ?? 50);
        return HttpResponse.json(listOf(world(size()), filtersOf(url), reviews(), offset, limit));
      }),
    ),
    http.get(
      `${BASE}/changes.geojson`,
      api(({ request }) => HttpResponse.json(pointsOf(world(size()), filtersOf(new URL(request.url)), reviews()))),
    ),
    http.get(
      `${BASE}/changes.csv`,
      guard(
        ({ request }) =>
          new HttpResponse(csvOf(world(size()), filtersOf(new URL(request.url)), reviews()), {
            headers: {
              "Content-Type": "text/csv; charset=utf-8",
              "Content-Disposition": 'attachment; filename="earthgrep-changes.csv"',
            },
          }),
      ),
    ),
    http.get(
      `${BASE}/photos/:id/:view/:year`,
      guard(async ({ params }) => {
        const s = scenario();
        const year = params.year === "before" ? "before" : "after";
        if (s === "offline") return HttpResponse.error();
        if (s === "photofail" && year === "after") return new HttpResponse(null, { status: 500 });
        if (s === "slow") await delay(year === "before" ? 1800 : 3600);
        const sample = world(size()).byId.get(String(params.id));
        const scene = sample?.scenes[Number(params.view)];
        if (!scene) return new HttpResponse(null, { status: 404 });
        // "Not checked" in the sample data means the older flight has no photo there.
        if (sample.property.status === "not_checked" && year === "before")
          return new HttpResponse(null, { status: 404 });
        const key = `${params.id}/${params.view}/${year}`;
        let blob = photos.get(key);
        if (!blob) {
          blob = paint(scene, year);
          photos.set(key, blob);
          if (photos.size > 160) photos.delete(photos.keys().next().value!);
        }
        const jpeg = await blob;
        if (!jpeg) return new HttpResponse(null, { status: 500 });
        return new HttpResponse(jpeg, {
          headers: { "Content-Type": "image/jpeg", "Cache-Control": "private, max-age=31536000, immutable" },
        });
      }),
    ),
  ];
}
