// What the mock backend does with a message (frontend-contract 5, 11): a script of events released over time, like
// the real agent but in seconds. Sites, seeds and checks are random, clearly fake and deterministic per job.
import concepts from "./fixtures/concepts.json";
import regions from "./fixtures/regions.json";

export interface Step {
  at: number; // ms after the job was created
  type: string;
  data: Record<string, unknown>;
}
export type Outcome =
  | { kind: "job"; steps: Step[]; status: "done" | "failed" }
  | { kind: "refuse"; status: number; error: Record<string, unknown> };

function rng(seed: string) {
  let h = 2166136261;
  for (const ch of seed) h = Math.imul(h ^ ch.charCodeAt(0), 16777619);
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967296;
  };
}

const error = (code: string, message: string, extra: Record<string, unknown> = {}) => ({
  code,
  message,
  retry_after_s: null,
  details: {},
  ...extra,
});

function concept(text: string) {
  const t = text.toLowerCase();
  const words: [string, string][] = [
    ["golf", "golf_course"],
    ["solar", "solar_plant"],
    ["parking", "parking"],
    ["retail", "retail"],
    ["shop", "retail"],
    ["farm", "farmland"],
    ["wood", "wood"],
    ["forest", "wood"],
    ["park", "park"],
    ["quarr", "quarry"],
    ["mine", "quarry"],
  ];
  const id = words.find(([w]) => t.includes(w))?.[1] ?? "golf_course";
  return concepts.concepts.find((c) => c.id === id)!;
}

function places(text: string, whole: boolean) {
  if (whole) return regions.regions;
  const t = text.toLowerCase();
  const named = [...regions.regions]
    .sort((a, b) => b.name.length - a.name.length)
    .filter((r) => t.includes(r.name.toLowerCase()));
  return named.length ? named.slice(0, 3) : regions.regions.filter((r) => r.id === "US-MA");
}

function sites(jobId: string, set: string, n: number, inRegions: typeof regions.regions) {
  const rand = rng(`${jobId}/sites`);
  return Array.from({ length: n }, (_, i) => {
    const r = inRegions[Math.floor(rand() * inRegions.length)];
    const [w, s, e, nn] = r.bbox;
    const lon = +(w + (e - w) * (0.2 + 0.6 * rand())).toFixed(5);
    const lat = +(s + (nn - s) * (0.2 + 0.6 * rand())).toFixed(5);
    const cells = 20 + Math.floor(rand() * 380);
    const d = Math.sqrt(cells * 1600) / 2 / 111_000;
    const id = `s_mock_${String(i + 1).padStart(3, "0")}`;
    return {
      type: "Feature",
      id,
      geometry: { type: "Point", coordinates: [lon, lat] },
      properties: {
        site_id: id,
        rank: i + 1,
        similarity: +(0.95 - (0.55 * i) / Math.max(1, n - 1)).toFixed(4),
        region: r.id,
        cell_count: cells,
        area_m2: cells * 1600,
        outline: {
          type: "Polygon",
          coordinates: [
            [
              [lon - d, lat - d],
              [lon + d, lat - d],
              [lon + d, lat + d],
              [lon - d, lat + d],
              [lon - d, lat - d],
            ],
          ],
        },
        verification: {
          status: "unverified" as string,
          confidence: null as number | null,
          reason: null as string | null,
        },
        links: { google_maps: `https://www.google.com/maps/@${lat},${lon},16z` },
        details: { chip_id: `chip_${id}`, mock: true, set },
      },
    };
  });
}

function results(id: string, sitesList: ReturnType<typeof sites>, regionIds: string[], replaces: string | null) {
  const xs = sitesList.map((s) => s.geometry.coordinates[0]);
  const ys = sitesList.map((s) => s.geometry.coordinates[1]);
  return {
    result_id: id,
    replaces,
    sites: { type: "FeatureCollection", features: sitesList },
    bbox: sitesList.length ? [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] : null,
    truncated: false,
    stats: {
      layer: "l40-2024",
      build_id: "mock-build",
      mode: "clusters",
      regions: regionIds,
      cells_scanned: 655_360 * regionIds.length,
      bytes_read: 47_185_920 * regionIds.length,
      ms_total: 2140,
      ms_search: 1010,
    },
  };
}

const VERDICTS = [
  ["confirmed", 0.93, "Fairways, greens and bunkers are clearly visible."],
  ["confirmed", 0.88, "A course with tee boxes and water hazards."],
  ["uncertain", 0.55, "Mown grass, but no greens can be made out."],
  ["confirmed", 0.84, "Fairways along a creek, a clubhouse to the north."],
  ["rejected", 0.81, "A sports park with soccer fields, not a golf course."],
  ["confirmed", 0.79, "Nine holes beside a residential area."],
  ["uncertain", 0.5, "Partly under cloud; the layout is unclear."],
  ["confirmed", 0.77, "Greens and sand traps visible."],
] as const;

const PLURAL: Record<string, string> = {
  golf_course: "golf courses",
  solar_plant: "solar plants",
  parking: "parking lots",
  retail: "retail parks",
  wood: "woods",
  park: "parks",
  quarry: "quarries",
};

/** The mock backend's answer to a message. */
export function outcome(text: string, jobId: string): Outcome {
  const t = text.toLowerCase();
  if (t.includes("spam"))
    return {
      kind: "refuse",
      status: 429,
      error: error("rate_limited", "Too many searches. Try again in 20 s.", { retry_after_s: 20 }),
    };
  if (/\bdown\b/.test(t))
    return {
      kind: "refuse",
      status: 503,
      error: error("search_unavailable", "Search is starting up.", { retry_after_s: 60 }),
    };
  const st = (at: number, phase: string, detail: string | null = null): Step => ({
    at,
    type: "status",
    data: { phase, detail },
  });
  const tool = (at: number, name: string, summary: string, ms: number): Step => ({
    at,
    type: "tool",
    data: { name, summary, ms },
  });
  if (t.includes("volcano")) {
    const available = concepts.concepts.map((c) => ({ id: c.id, label: c.label }));
    return {
      kind: "job",
      status: "failed",
      steps: [
        st(0, "queued"),
        st(300, "parsing"),
        tool(700, "plan", "Read the question: volcanoes, contiguous US", 380),
        {
          at: 1000,
          type: "error",
          data: error("concept_unknown", "I can't search for volcanoes yet.", { details: { available } }),
        },
        st(1050, "failed"),
      ],
    };
  }
  if (/\b(hawaii|alaska|puerto rico|canada|mexico|france)\b/.test(t)) {
    const place = t
      .match(/\b(hawaii|alaska|puerto rico|canada|mexico|france)\b/)![1]
      .replace(/\b\w/g, (c) => c.toUpperCase());
    return {
      kind: "job",
      status: "failed",
      steps: [
        st(0, "queued"),
        st(300, "parsing"),
        {
          at: 900,
          type: "error",
          data: error("region_unknown", `I can only search the contiguous US, not ${place}.`, {
            details: { region: place },
          }),
        },
        st(950, "failed"),
      ],
    };
  }
  const whole = /whole us|united states|\busa\b|\bthe us\b|contiguous|america/.test(t);
  const c = concept(text);
  const where = places(text, whole);
  const ids = where.map((r) => r.id);
  const area = whole ? "the contiguous US" : where.map((r) => r.name).join(", ");
  const plural = PLURAL[c.id] ?? c.label.toLowerCase();
  const plan: Step = {
    at: 900,
    type: "plan",
    data: { concept: c.id, concept_label: c.label, regions: ids, k: 100, layer: "l40-2024" },
  };
  if (/\b(nothing|nowhere)\b/.test(t)) {
    return {
      kind: "job",
      status: "done",
      steps: [
        st(0, "queued"),
        st(300, "parsing"),
        plan,
        st(1200, "searching", `${area}, cluster index`),
        { at: 2000, type: "results", data: results(`r-${jobId}-1`, [], ids, null) },
        {
          at: 2100,
          type: "message",
          data: { role: "agent", text: `No places similar to ${plural} found in ${area}.`, format: "plain" },
        },
        st(2150, "done"),
      ],
    };
  }
  const scale = whole ? 2 : 1; // the whole country takes about twice as long (~8 s)
  const rand = rng(`${jobId}/seeds`);
  const [w, s, e, n] = where[0].bbox;
  const seeds = Array.from({ length: 10 }, (_, i) => ({
    id: `seed_mock_${i + 1}`,
    name: `Mock example ${i + 1}`,
    lon: +(w + (e - w) * rand()).toFixed(5),
    lat: +(s + (n - s) * rand()).toFixed(5),
    source: ["osm", "wikidata", "web"][i % 3],
    kept: i < 8,
    reason: i < 8 ? null : "The aerial image shows a parking lot, not this kind of place.",
    chip_id: `chip_seed_mock_${i + 1}`,
  }));
  const first = sites(jobId, "r1", whole ? 40 : 24, where);
  const checked = first.slice(0, VERDICTS.length);
  const checks = checked.map((site, i) => ({
    at: (3000 + i * 120) * scale,
    type: "check",
    data: {
      site_id: site.id,
      status: VERDICTS[i][0],
      confidence: VERDICTS[i][1],
      reason: VERDICTS[i][2],
      chip_id: `chip_${site.id}`,
    },
  }));
  const second = first.map((site, i) =>
    i < VERDICTS.length
      ? {
          ...site,
          properties: {
            ...site.properties,
            verification: { status: VERDICTS[i][0], confidence: VERDICTS[i][1], reason: VERDICTS[i][2] },
          },
        }
      : site,
  );
  const confirmed = VERDICTS.filter((v) => v[0] === "confirmed").length;
  const steps: Step[] = [
    st(0, "queued"),
    st(300 * scale, "parsing"),
    tool(700 * scale, "plan", `Read the question: ${plural}, ${area}`, 410),
    { ...plan, at: 900 * scale },
    tool(1200 * scale, "osm", `Found 37 ${plural} in OSM`, 1830),
    { at: 1500 * scale, type: "seeds", data: { seeds } },
    tool(1800 * scale, "look", "Looked at 10 aerial images of the examples; kept 8", 2400),
    st(2000 * scale, "searching", `${area}, cluster index`),
    tool(2600 * scale, "search", `Scored ${(655_360 * ids.length).toLocaleString("en-US")} cells`, 1010),
    { at: 2800 * scale, type: "results", data: results(`r-${jobId}-1`, first, ids, null) },
    st(2900 * scale, "verifying"),
    ...checks,
    { at: 4000 * scale, type: "results", data: results(`r-${jobId}-2`, second, ids, `r-${jobId}-1`) },
    {
      at: 4100 * scale,
      type: "message",
      data: {
        role: "agent",
        format: "markdown",
        text:
          `I found **${first.length}** places in ${area} that look like ${plural}. I checked the top ` +
          `${checked.length} on aerial images: **${confirmed} confirmed**, ` +
          `${checked.length - confirmed - 1} uncertain, 1 rejected.\n\n` +
          "Similarity is not a probability: lower ranks are less certain.",
      },
    },
    { at: 4150 * scale, type: "trace", data: { note: "a future event type: the app must ignore it" } },
    st(4200 * scale, "done"),
  ];
  if (whole)
    steps.splice(9, 0, {
      at: 2400 * scale,
      type: "message",
      data: { role: "system", text: "Searching all 49 regions takes a little longer.", format: "plain" },
    });
  return { kind: "job", status: "done", steps: steps.sort((a, b) => a.at - b.at) }; // seq follows time
}
