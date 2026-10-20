// A job's events folded into what the chat and the map show. Event types the app does not know are skipped, so
// the backend can add types without breaking the app (frontend-contract 4.1, 4.4, 11).
import type {
  CheckData,
  ErrorBody,
  JobEvent,
  MessageData,
  PlanData,
  ResultsData,
  Seed,
  Site,
  StatusData,
  ToolData,
} from "../api/client";

export interface JobView {
  phase: string | null;
  detail: string | null;
  tools: ToolData[];
  plan: PlanData | null;
  seeds: Seed[];
  messages: MessageData[];
  results: ResultsData | null; // the set to show: the latest, after any replaces
  checks: Record<string, CheckData>; // by site_id
  error: ErrorBody | null;
}

const KNOWN = new Set(["status", "plan", "message", "results", "error", "tool", "seeds", "check"]);
const warned = new Set<string>();
const views = new WeakMap<JobEvent[], JobView>();

/** The view of a turn's events; the same array gives the same view, so unchanged turns keep their identity. */
export function viewOf(events: JobEvent[]): JobView {
  let v = views.get(events);
  if (!v) views.set(events, (v = build(events)));
  return v;
}

function build(events: JobEvent[]): JobView {
  const v: JobView = {
    phase: null,
    detail: null,
    tools: [],
    plan: null,
    seeds: [],
    messages: [],
    results: null,
    checks: {},
    error: null,
  };
  for (const e of [...events].sort((a, b) => a.seq - b.seq)) {
    const d = e.data as Record<string, unknown>;
    if (!KNOWN.has(e.type)) {
      if (import.meta.env.DEV && !warned.has(e.type)) {
        warned.add(e.type);
        console.info(`earthgrep: ignoring event type "${e.type}"`);
      }
      continue;
    }
    if (e.type === "status") {
      const s = d as unknown as StatusData;
      v.phase = s.phase;
      v.detail = s.detail ?? null;
    } else if (e.type === "tool") v.tools.push(d as unknown as ToolData);
    else if (e.type === "plan") v.plan = d as unknown as PlanData;
    else if (e.type === "seeds") {
      const byId = new Map(v.seeds.map((s) => [s.id, s]));
      for (const s of (d as unknown as { seeds: Seed[] }).seeds ?? []) byId.set(s.id, s);
      v.seeds = [...byId.values()];
    } else if (e.type === "message") v.messages.push(d as unknown as MessageData);
    else if (e.type === "results")
      v.results = d as unknown as ResultsData; // a later set always wins
    else if (e.type === "check") {
      const c = d as unknown as CheckData;
      v.checks[c.site_id] = c;
    } else if (e.type === "error") v.error = d as unknown as ErrorBody;
  }
  return v;
}

export type Item =
  | { kind: "steps"; tools: ToolData[] }
  | { kind: "plan" | "seeds" | "checks" | "results" | "error" }
  | { kind: "message"; message: MessageData };

/**
 * The order to draw a job's events in: consecutive tool steps as one list, one strip of example places, one summary
 * of the checks (where the first arrived), the result set once (where its latest version arrived). Values are
 * read from viewOf; status events are the progress line, not items.
 */
export function timeline(events: JobEvent[]): Item[] {
  const items: Item[] = [];
  const once = (kind: "plan" | "seeds" | "checks" | "error") => {
    if (!items.some((i) => i.kind === kind)) items.push({ kind });
  };
  for (const e of [...events].sort((a, b) => a.seq - b.seq)) {
    const last = items.at(-1);
    if (e.type === "tool") {
      const t = e.data as unknown as ToolData;
      if (last?.kind === "steps") last.tools.push(t);
      else items.push({ kind: "steps", tools: [t] });
    } else if (e.type === "message") items.push({ kind: "message", message: e.data as unknown as MessageData });
    else if (e.type === "results") {
      const at = items.findIndex((i) => i.kind === "results");
      if (at >= 0) items.splice(at, 1);
      items.push({ kind: "results" });
    } else if (e.type === "check") once("checks");
    else if (e.type === "plan" || e.type === "seeds" || e.type === "error") once(e.type);
  }
  return items;
}

/** A site's verification: the latest check event for it, else what the results said. */
export function verdict(site: Site, checks: Record<string, CheckData>) {
  const c = checks[site.properties.site_id];
  const v = site.properties.verification;
  return c
    ? { status: c.status, confidence: c.confidence ?? null, reason: c.reason ?? null, chipId: c.chip_id ?? null }
    : {
        status: v.status,
        confidence: v.confidence ?? null,
        reason: v.reason ?? null,
        chipId: (site.properties.details?.chip_id as string | null | undefined) ?? null,
      };
}

/** Phases in words for the progress line (frontend-contract 3.2); unknown phases show as they come. */
export function phaseText(phase: string | null, detail: string | null): string {
  const words: Record<string, string> = {
    queued: "Waiting for a free agent…",
    parsing: "Understanding your question…",
    searching: detail ? `Searching ${detail}…` : "Searching…",
    verifying: "Checking the results on aerial images…",
  };
  return (phase && words[phase]) || detail || (phase ? `${phase}…` : "Starting…");
}
