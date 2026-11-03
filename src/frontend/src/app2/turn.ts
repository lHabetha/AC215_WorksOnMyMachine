// One agent turn's v2 events (API 1.3, agent_schemas EventType) folded into what /app2 draws: the process panel's
// items in order (thinking, tool calls with what they produced), the cost, the searches, scopes, rounds, checks, what
// was shown and the final message. Pure: the whole list is folded again on every poll, which is cheap (a 500-place
// turn has ~550 events). Unknown event types and fields are ignored, as the contract asks.
import type { components } from "../api/schema";

type S = components["schemas"];
export type Tier = S["Tier"];
export interface JobEvent {
  seq: number;
  type: string;
  at: string;
  data: unknown;
}

export interface ThinkingItem {
  kind: "thinking";
  key: string;
  block: number;
  text: string;
  at: string;
}
export interface ToolItem {
  kind: "tool";
  key: string;
  callId: string;
  stepId: string;
  tool: string;
  input: Record<string, unknown>;
  searchId: string | null;
  startedAt: string;
  end: S["ToolEnd"] | null; // null while it runs
  endedAt: string | null;
  // What the tool sent to the app while it ran: the process panel shows it under the call.
  scope: S["Scope"] | null;
  examples: S["ExamplesData"] | null;
  rounds: S["RoundData"][];
  checks: S["CheckResultData"][];
  show: S["ShowData"] | null;
}
export type ProcessItem = ThinkingItem | ToolItem;

/** The area the search scans, as GeoJSON: the scope's polygon (a drawn mask, or a region's outline). */
export const searchArea = (s: S["Scope"] | null | undefined) =>
  (s?.polygon ?? null) as { type: string; coordinates: unknown } | null;

export interface TurnView {
  items: ProcessItem[];
  phase: string; // the last status phase: queued, running, done, failed, cancelled
  running: boolean;
  runningTool: string | null;
  startedAt: string | null;
  endedAt: string | null;
  cost: S["CostData"] | null;
  searches: S["SearchesData"] | null;
  scopes: Record<string, S["Scope"]>; // by search id
  rounds: Record<string, S["RoundData"]>; // by round id, the latest version (tiers come after the check)
  latestRound: Record<string, string>; // search id -> round id
  checks: Record<string, S["CheckResultData"]>; // by place id, the latest
  show: S["ShowData"] | null;
  files: S["FileData"][]; // what make_file wrote, in order: download cards under the answer
  final: S["FinalData"] | null;
  error: S["ErrorBody"] | null;
  steps: number; // tool calls
  checked: number; // places checked (distinct)
}

const ENDED = new Set(["done", "failed", "cancelled"]);

export function foldTurn(events: readonly JobEvent[]): TurnView {
  const v: TurnView = {
    items: [],
    phase: "queued",
    running: true,
    runningTool: null,
    startedAt: events[0]?.at ?? null,
    endedAt: null,
    cost: null,
    searches: null,
    scopes: {},
    rounds: {},
    latestRound: {},
    checks: {},
    show: null,
    files: [],
    final: null,
    error: null,
    steps: 0,
    checked: 0,
  };
  const open: ToolItem[] = []; // tools started and not ended, latest last
  const byCall = new Map<string, ToolItem>();
  const current = () => open.at(-1) ?? null;

  for (const e of [...events].sort((a, b) => a.seq - b.seq)) {
    const d = (e.data ?? {}) as Record<string, unknown>;
    switch (e.type) {
      case "status":
        v.phase = String(d.phase ?? v.phase);
        if (ENDED.has(v.phase)) v.endedAt ??= e.at;
        break;
      case "thinking": {
        const t = d as S["ThinkingDelta"];
        const last = v.items.at(-1);
        if (last?.kind === "thinking" && last.block === t.block) last.text += t.delta;
        else v.items.push({ kind: "thinking", key: `t${e.seq}`, block: t.block, text: t.delta, at: e.at });
        break;
      }
      case "tool_start": {
        const t = d as S["ToolStart"];
        const item: ToolItem = {
          kind: "tool",
          key: `c${t.call_id}`,
          callId: t.call_id,
          stepId: t.step_id,
          tool: t.tool,
          input: t.input ?? {},
          searchId: t.search_id ?? null,
          startedAt: e.at,
          end: null,
          endedAt: null,
          scope: null,
          examples: null,
          rounds: [],
          checks: [],
          show: null,
        };
        v.items.push(item);
        open.push(item);
        byCall.set(t.call_id, item);
        v.steps += 1;
        break;
      }
      case "tool_end": {
        const t = d as S["ToolEnd"];
        const item = byCall.get(t.call_id);
        if (!item) break;
        item.end = t;
        item.endedAt = e.at;
        open.splice(open.indexOf(item), 1);
        break;
      }
      case "searches":
        v.searches = d as S["SearchesData"];
        break;
      case "scope": {
        const s = d as S["ScopeData"];
        v.scopes[s.search_id] = s.scope;
        if (current()) current()!.scope = s.scope;
        break;
      }
      case "examples":
        if (current()) current()!.examples = d as S["ExamplesData"];
        break;
      case "check_result": {
        const c = d as S["CheckResultData"];
        if (!v.checks[c.place_id]) v.checked += 1;
        v.checks[c.place_id] = c;
        current()?.checks.push(c);
        break;
      }
      case "round": {
        const r = d as S["RoundData"];
        v.rounds[r.round_id] = r;
        v.latestRound[r.search_id] = r.round_id;
        const item = current();
        if (item) item.rounds = [...item.rounds.filter((x) => x.round_id !== r.round_id), r];
        break;
      }
      case "show":
        v.show = d as S["ShowData"];
        if (current()) current()!.show = v.show;
        break;
      case "cost":
        v.cost = d as S["CostData"];
        break;
      case "file": {
        const f = d as S["FileData"];
        if (!v.files.some((x) => x.file_id === f.file_id)) v.files.push(f);
        break;
      }
      case "final":
        v.final = d as S["FinalData"];
        break;
      case "error":
        v.error = d as S["ErrorBody"];
        break;
      default:
        break; // a type added later: ignored
    }
  }
  v.running = !ENDED.has(v.phase) && !v.final;
  v.runningTool = v.running ? (current()?.tool ?? null) : null;
  return v;
}

export type Listed = S["ResultItem"] & { tier: Tier; check: S["CheckResultData"] | null };

/** The places the results sidebar and the map list: the shown round's, in display order; before anything is shown,
 * the latest round of the active search as it comes in. Tiers follow the latest check of each place. */
export function listed(v: TurnView): Listed[] {
  const roundId = v.show?.round_id ?? latestActiveRound(v);
  const round = roundId ? v.rounds[roundId] : undefined;
  if (!round) return [];
  const byId = new Map(round.results.map((r) => [r.place_id, r]));
  const order = v.show?.round_id === roundId ? v.show.place_ids : round.results.map((r) => r.place_id);
  return order.flatMap((id) => {
    const r = byId.get(id);
    if (!r) return [];
    const check = v.checks[id] ?? null;
    return [{ ...r, tier: check ? check.label : r.tier, check }];
  });
}

function latestActiveRound(v: TurnView): string | null {
  const active = v.searches?.active_search_id;
  if (active && v.latestRound[active]) return v.latestRound[active]!;
  const all = Object.values(v.rounds);
  return all.at(-1)?.round_id ?? null;
}

/** Seconds from the first event to the end (or to `now` while running). */
export function elapsedS(v: TurnView, now = Date.now()): number {
  if (!v.startedAt) return 0;
  const end = v.endedAt ? Date.parse(v.endedAt) : now;
  return Math.max(0, Math.round((end - Date.parse(v.startedAt)) / 1000));
}

/** The tool a turn is running now (the latest tool_start without its tool_end), without folding the whole turn. */
export function runningToolOf(events: readonly JobEvent[]): string | null {
  const ended = new Set<string>();
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i]!;
    const d = (e.data ?? {}) as { call_id?: string; tool?: string };
    if (e.type === "final") return null;
    if (e.type === "tool_end" && d.call_id) ended.add(d.call_id);
    if (e.type === "tool_start" && d.call_id && !ended.has(d.call_id)) return d.tool ?? null;
  }
  return null;
}

const plain = (s: string) =>
  s
    .toLowerCase()
    .replace(/[*_`]/g, "")
    .replace(/\s+/g, " ")
    .replace(/[.\s]+$/, "");

/** A line the code adds under the answer ("Changed since round 1: ...", the scope line), unless the agent's text
 * already contains it. */
export function changedLine(text: string, changed: string | null | undefined): string | null {
  if (!changed) return null;
  return plain(text).includes(plain(changed)) ? null : changed;
}
