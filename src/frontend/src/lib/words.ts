// What a search found, in words: titles and lines for the column and the card. No DOM, so it is unit-tested.
import type { JobView } from "../state/events";
import type { Kind, Place } from "../state/places";

export function plural(noun: string, n = 2) {
  if (n === 1) return noun;
  const words = noun.split(" ");
  const last = words.pop() ?? "";
  const many = /[^aeiou]y$/.test(last)
    ? `${last.slice(0, -1)}ies`
    : /(s|x|z|ch|sh)$/.test(last)
      ? `${last}es`
      : /(ing|land|wood)$/.test(last)
        ? last
        : `${last}s`;
  return [...words, many].join(" ");
}

export const capitalise = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
export const count = (n: number, noun: string) => `${n.toLocaleString("en-US")} ${plural(noun, n)}`;
export const withArticle = (noun: string) => `${/^[aeiou]/i.test(noun) ? "an" : "a"} ${noun}`;

/** The kind of place a search looked for, in lower case ("golf course"), or null before it is read. */
export const nounOf = (view: JobView | null) => view?.plan?.concept_label?.toLowerCase() ?? null;

/** "l40-2024" -> 2024 */
export const yearOf = (layer: string | null | undefined) => {
  const m = /(\d{4})$/.exec(layer ?? "");
  return m ? Number(m[1]) : null;
};

export function placeTitle(p: Place, noun: string | null) {
  const what = noun ?? "place";
  if (p.name) return p.name;
  if (p.kind === "example" || p.kind === "mapped") return `Unnamed ${what}`;
  return `Possible ${what}`;
}

const MAP_SAYS: Record<Kind, string> = {
  example: "Example the search learned from",
  mapped: "Mapped, found without being shown it",
  new: "Not on the map",
  found: "",
};
const CHECK_SAYS: Record<string, string> = {
  confirmed: "Confirmed on the aerial image",
  rejected: "Rejected on the aerial image",
  uncertain: "Unclear on the aerial image",
};

/** One line under a place's name: what the map says of it, and the agent's check when there is one. */
export function placeLine(p: Place) {
  return [MAP_SAYS[p.kind], CHECK_SAYS[p.check.status]].filter(Boolean).join(". ") || "Found by the vector search";
}

const MAP_CARD: Record<Kind, string> = {
  example: "Mapped in OpenStreetMap; one of the examples the search learned from.",
  mapped: "Mapped in OpenStreetMap. The search found it without being shown it.",
  new: "Not on the map. The vector search found it from its likeness to the examples; check it on the image.",
  found: "The vector search found it from its likeness to the examples; check it on the image.",
};

/** The card's sentence about a place. */
export function placeAbout(p: Place) {
  return MAP_CARD[p.kind];
}

export const question = (noun: string | null) =>
  noun ? `Is this ${withArticle(noun)}?` : "Is this what you are looking for?";

/** "Checked 8 on aerial images: 5 confirmed, 2 uncertain, 1 rejected." */
export function checkNote(places: Place[]) {
  const checked = places.filter((p) => p.check.status !== "unverified");
  if (!checked.length) return null;
  const parts = ["confirmed", "uncertain", "rejected"]
    .map((s) => [s, checked.filter((p) => p.check.status === s).length] as const)
    .filter(([, n]) => n)
    .map(([s, n]) => `${n} ${s}`);
  return `Checked ${checked.length} on aerial images: ${parts.join(", ")}.`;
}

// ---- /app2 (search agent v2): every label the new app shows, so they can be renamed here without touching the enums
// of agent_schemas.py (Tier, ShowFilter). ----

/** The results sidebar's groups, most to least sure (agent_schemas Tier, TIER_ORDER). */
export const TIER_ORDER = ["sure_yes", "likely_yes", "unsure", "unchecked", "likely_no", "sure_no"] as const;
export type TierId = (typeof TIER_ORDER)[number];
export const TIER_WORDS: Record<TierId, string> = {
  sure_yes: "Sure",
  likely_yes: "Probably",
  unsure: "Unsure",
  unchecked: "Not checked",
  likely_no: "Probably not",
  sure_no: "Sure not",
};

/** The results filter (agent_schemas ShowFilter). */
export const FILTER_WORDS = { default: "Default", all: "All", sure: "Sure" } as const;

export const PANE_WORDS = {
  chats: "Chats",
  chat: "Chat",
  map: "Map",
  results: "Results",
  newChat: "New chat",
  closeChat: "Close chat",
  reopenChat: "Re-open chat",
  fold: (pane: string) => `Fold ${pane.toLowerCase()}`,
  account: "Account",
} as const;

/** "1 min 12 s", "45 s". */
export function duration(s: number) {
  const m = Math.floor(s / 60);
  return m ? `${m} min ${Math.round(s % 60)} s` : `${Math.round(s)} s`;
}

/** "$0.21"; under a cent "<$0.01". */
export const usd = (x: number) => (x > 0 && x < 0.005 ? "<$0.01" : `$${x.toFixed(2)}`);

/** The folded process panel: "Worked 1 min 12 s · 18 steps · 100 checked · $0.21" (cost only where it is shown). */
export function processLine(p: {
  seconds: number;
  steps: number;
  checked: number;
  usd: number | null;
  ended?: string;
}) {
  const verb = p.ended === "cancelled" ? "Stopped after" : p.ended === "failed" ? "Failed after" : "Worked";
  return [
    `${verb} ${duration(p.seconds)}`,
    count(p.steps, "step"),
    p.checked ? `${p.checked.toLocaleString("en-US")} checked` : null,
    p.usd === null ? null : usd(p.usd),
  ]
    .filter(Boolean)
    .join(" · ");
}

export const CHAT_WORDS = {
  empty: "Name a kind of place and where to look.",
  emptyExamples: "Name a kind of place and where to look, or start with one of these:",
  examples: "Example searches",
  sees: "Earthgrep finds places that look alike from space. It sees sites from about half a hectare up: farms, mines, airports, solar plants, not cars or single houses.",
  loading: "Loading the chat…",
  missing: "This chat does not exist, or it was deleted.",
  placeholder: "Find…",
  message: "Message",
  send: "Send",
  stop: "Stop",
  sending: "Sending…",
  about: (handle: string | null, title: string | null) =>
    `About ${[handle, title].filter(Boolean).join(" · ") || "these results"}`,
  aboutClear: "Not about this search",
  working: "Working…",
  stalled: "This is taking longer than usual — the server may have restarted.",
  retry: "Retry",
  retried: "Sent again below.",
  newVersion: "A new version of Earthgrep is available.",
  reload: "Reload",
  ended: (why: string) =>
    ({
      failed: "Something went wrong on our side. Try again.",
      cancelled: "Stopped.",
      expired: "This answer is no longer stored.",
      timeout: "No answer after 22 minutes. Try again.",
      network: "The connection to Earthgrep dropped.",
      session: "Your session ended. Sign in again.",
    })[why] ?? "Ended.",
} as const;

/** The agent picker in the composer (like a model picker): which agent a new chat talks to. */
export const AGENT_WORDS = {
  pick: "Agent",
  name: { default: "Earthgrep", massachusetts: "Massachusetts" },
  about: {
    default: "Searches the whole map",
    massachusetts: "Only Massachusetts, with MassGIS aerial photos and parcels",
  },
  locked: "Each chat keeps its agent. Start a new chat to switch.",
} as const;

/** The process panel's name for each tool call (unknown tools show their own name). */
export const TOOL_WORDS: Record<string, string> = {
  set_scope: "Scope",
  set_polygon: "Area",
  find_examples: "Examples",
  search: "Search",
  check: "Check",
  show: "Show",
  find_feedback: "Feedback",
  make_file: "File",
  look: "Look",
  massgis_look: "MassGIS photos",
  parcel_info: "Parcels",
  web_search: "Web search",
  web_fetch: "Web page",
};

export const PROCESS_WORDS = {
  thinking: "Thinking",
  thinkingMore: "Show all of the thinking",
  input: "Input",
  output: "Full output",
  loadingOutput: "Loading the full output…",
  noOutput: "The full output is not available.",
  running: "running",
  next: "Next",
  more: (n: number) => `and ${n.toLocaleString("en-US")} more`,
  cost: (spent: string, budget: string) => `${spent} of ${budget}`,
  examples: (accepted: number, areas: number) => `${count(accepted, "example")} accepted from ${count(areas, "area")}`,
  round: (n: number, type: string, places: number) => `Round ${n} · ${type} · ${count(places, "place")}`,
  open: "Show the steps",
  close: "Hide the steps",
} as const;

/** Above and under the final message. */
/** The download cards of the files the agent wrote (make_file). */
export const FILE_WORDS = {
  kind: { pdf: "PDF report", csv: "CSV", geojson: "GeoJSON" } as Record<string, string>,
  download: "Download",
  downloading: "Downloading…",
  failed: "The download did not work. Try again.",
};

/** "27 kB", "1.4 MB" */
export const fileSize = (bytes: number) =>
  bytes < 1_000_000 ? `${Math.max(1, Math.round(bytes / 1000))} kB` : `${(bytes / 1_000_000).toFixed(1)} MB`;

export const FINAL_WORDS = {
  newSearch: "New search",
  showAgain: "Show on the map",
  reload: "Show results again",
  reloading: "Loading the results…",
  reloadFailed: "The results did not load.",
  reloadEmpty: "No results were saved for this answer.",
  question: "Question",
  export: "Export",
  cantAnswer: (reason: string | null) =>
    ({
      outside_coverage: "Outside the searchable area",
      too_few_cells: "Area too small",
      not_visible: "Not visible in the satellite data",
      change_over_time: "Change over time: not yet",
      year_not_served: "No data for that year",
      sensitive: "Not searchable",
      nothing_reliable: "Nothing reliable found",
      budget: "Stopped at the limit",
    })[reason ?? ""] ?? "Can't answer",
} as const;

/** The large view of a checked chip. */
export const VIEWER_WORDS = {
  title: "Checked image",
  open: (label: string, score: string, image: string | null) =>
    `Open the checked image: ${label} ${score}${image ? `, ${image}` : ""}`,
  coarse: "coarse: small things may not show",
  of: (i: number, n: number) => `${i} of ${n}`,
  prev: "Previous image",
  next: "Next image",
  close: "Close",
  capped: "capped: the image is too coarse to be sure",
  noImage: "No image was kept for this place.",
  // a change check: the two photos Haiku compared, each with its real capture date ("Before · photo Apr 2018")
  side: (side: "before" | "after", date: string | null) =>
    `${side === "before" ? "Before" : "After"}${date ? ` · photo ${date}` : ""}`,
  photo: (date: string) => `photo ${date}`,
} as const;

/** The imagery a check saw (check_result.image_source), in words. Unknown names show as they are. */
export const IMAGE_SOURCE_WORDS: Record<string, string> = {
  naip: "NAIP",
  sentinel2: "Sentinel-2",
  esri: "Esri",
  cbers4a: "CBERS-4A",
  ign_fr: "IGN France",
  pnoa_es: "PNOA Spain",
  pdok_nl: "PDOK Netherlands",
  swissimage_ch: "SWISSIMAGE",
  basemap_at: "basemap.at",
  cuzk_cz: "ČÚZK Czechia",
  mml_fi: "MML Finland",
  dfd_dk: "Dataforsyningen Denmark",
  lio_on: "LIO Ontario",
  mrnf_qc: "MRNF Québec",
  gugik_pl: "GUGiK Poland",
  omw_vl: "Digitaal Vlaanderen",
  spw_wa: "SPW Wallonia",
};

/** Images this coarse (metres per pixel) cannot show small things; the checker warns the agent from the same 5 m. */
export const COARSE_IMAGE_M = 5;

const metres = (m: number) => `${m < 1 ? m.toFixed(2).replace(/0$/, "") : Number(m.toFixed(1))} m`;

/** "Sentinel-2 · 10 m", "NAIP · 0.6 m"; null when the check said nothing about its image. */
export function imageLine(source: string | null | undefined, gsdM: number | null | undefined): string | null {
  const de = source ? /^de_([a-z]{2})$/.exec(source) : null;
  const name = source ? (IMAGE_SOURCE_WORDS[source] ?? (de ? `Germany DOP (${de[1]!.toUpperCase()})` : source)) : null;
  const parts = [name, gsdM ? metres(gsdM) : null].filter(Boolean);
  return parts.length ? parts.join(" · ") : null;
}

export const isCoarse = (gsdM: number | null | undefined) => (gsdM ?? 0) >= COARSE_IMAGE_M;

/** The image preview beside a result (hover or focus in the results sidebar). */
export const PREVIEW_WORDS = {
  unchecked: "Not checked yet",
  uncheckedWhy: "Haiku hasn't looked at this place's image.",
  coarse: "coarse",
} as const;

/** The search area boxed in on the map (MapPane's tag): "Searching Massachusetts · 2025 · 40 m". */
export const AREA_WORDS = {
  tag: (running: boolean, label: string, year: number, resolutionM: number) =>
    `${running ? "Searching" : "Searched"} ${label} · ${year} · ${resolutionM} m`,
  title: "The area this search scans; outside it is dimmed",
} as const;

/** A found place by its nearest town (app2/towns.ts). */
export const NEAR_WORDS = {
  at: (town: string, area: string) => `${town}, ${area}`,
  near: (km: number, dir: string, town: string, area: string) => `${km} km ${dir} of ${town}, ${area}`,
} as const;

/** The map's key to its dots: one entry per tier on the map. */
export const LEGEND_WORDS = { title: "How sure the check is" } as const;

/** The map's year slider (app2/YearSlider.tsx). */
export const YEAR_WORDS = {
  title: "The year of the map's photo: point at it or tap it to choose another",
  slider: "Year of the map's photo",
  swap: (y: number) => `Show ${y}`,
  swapTitle: (from: number, to: number) => `The search compared ${from} with ${to}: switch between them`,
  compareTitle: (from: number, to: number) => `Compare the photos of ${from} and ${to}: switch between them`,
  /** The folded label of a change search, read aloud ("2018 → 2024" shows an arrow). */
  pair: (from: number, to: number, shown: number) => `${from} to ${to}, showing ${shown}`,
} as const;

/** The places a search found: the summary under the final message, the results pane and a place's own page. */
export const FINDS_WORDS = {
  places: (n: number) => count(n, "place"),
  likely: (n: number) => count(n, "likely match"),
  ofAll: (n: number) => `of ${count(n, "place")}`,
  seeAll: (n: number) => `See all ${count(n, "place")}`,
  open: (rank: number, where: string) => `Open #${rank}, ${where}`,
  back: "All places",
  of: (i: number, n: number) => `${i} of ${n}`,
  prev: "Previous place",
  next: "Next place",
  tierBar: "Places by how sure the check is",
  where: "Where",
  coordinates: "Coordinates",
  size: "Size",
  rank: "Search rank",
  rankOf: (rank: number, round: number, type: string) => `#${rank} in round ${round} (${type})`,
  searchScore: "Search score",
  checkScore: "Check score",
  ref: "Reference",
  image: "Image",
  noReason: "The check gave no reason.",
  seen: (s: string) =>
    ({ clear: "Clearly visible", limited: "Partly visible", not_visible: "Not visible in the image" })[s] ?? s,
  capped: "The image is too coarse to be sure.",
  notChecked: "Not checked yet: no one has looked at its image.",
  copy: "Copy",
  copied: "Copied",
  onMap: "Show on the map",
  showAll: (n: number) => `Show all ${count(n, "place")}`,
  showArea: "Show the whole area",
  exportAs: "Export",
  exportHint: "Every place of this round, with scores, reasons and coordinates",
  googleMaps: "Google Maps",
  osm: "OpenStreetMap",
  digDeeper: "Dig deeper",
  whatIs: "What is it?",
  moreLike: "More like this",
  ask: "Ask about it",
  nearby: (km: number) => `Nearby, within ${km} km`,
  km: (d: number) => (d < 1 ? `${Math.round(d * 1000)} m` : `${d.toFixed(1)} km`),
} as const;

/** What a "Dig deeper" button puts in the composer (the user can edit it before sending). */
export const DIG_WORDS = {
  whatIs: (ref: string, at: string) => `What is ${ref} at ${at}? Look it up and tell me what is there.`,
  moreLike: (ref: string, at: string) => `Find more places like ${ref} (${at}).`,
  ask: (ref: string, at: string) => `About ${ref} (${at}): `,
} as const;
