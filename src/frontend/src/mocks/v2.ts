// The v2 mock backend (API 1.3): chats, a job replayed from the P06 fixtures (fixtures/v2, made by
// scripts/gen_v2_fixtures.py) at mock speed, Stop, and each process step's full input and output. Pure functions over
// a small state, so they are unit-tested; handlers.ts routes /api/v1 to them while the v2 harness is on (on /app2, or
// the switch `v2Harness`). Everything here is made up.
import type { components } from "../api/schema";
import cantAnswer from "./fixtures/v2/cant-answer.json";
import golf from "./fixtures/v2/golf-ma.json";
import outlines from "./fixtures/v2/outlines.json";
import places500 from "./fixtures/v2/places-500.json";
import question from "./fixtures/v2/question.json";
import refined from "./fixtures/v2/refined.json";
import report from "./fixtures/v2/report.json";
import waldo from "./fixtures/v2/waldo.json";
import reportCsv from "./fixtures/v2/files/earthgrep-golf-courses-round-1.csv?raw";
import reportPdf from "./fixtures/v2/files/earthgrep-golf-courses-round-1.pdf?inline";

type S = components["schemas"];
type Fixture = { text: string; events: { seq: number; type: string; at: string; data: Record<string, unknown> }[] };
export const FIXTURES = {
  golf,
  refined,
  question,
  "cant-answer": cantAnswer,
  "places-500": places500,
  report,
  waldo,
} as unknown as Record<string, Fixture>;
export type FixtureName = keyof typeof FIXTURES;

/** Which recorded job answers a message. A follow-up in a chat that already searched replays the refined round. */
export function pickFixture(text: string, followUp: boolean): FixtureName {
  const t = text.toLowerCase();
  if (/waldo|wally/.test(t)) return "waldo"; // the easter egg (the real agent asks Haiku after this pre-check)
  if (/\bgeorgia\b/.test(t)) return "question";
  if (/kenya|africa|moon|antarctica/.test(t)) return "cant-answer";
  if (/\b500\b|show (me )?(all|everything)/.test(t)) return "places-500";
  if (/\b(pdf|report|file|spreadsheet|csv|download)s?\b/.test(t)) return "report";
  if (followUp || /again|refine|parks/.test(t)) return "refined";
  return "golf";
}

export interface MockJob2 {
  job_id: string;
  chat_id: string;
  client_msg_id: string;
  text: string;
  fixture: FixtureName;
  created: number; // ms
  cancelled_at?: number; // ms since created
}
export interface MockChat {
  id: string;
  title: string;
  created: number;
  updated: number;
  deleted?: boolean;
  jobs: string[];
}
export interface MockState {
  chats: Record<string, MockChat>;
  jobs: Record<string, MockJob2>;
}

/** check_result events name the imagery they saw (#178): NAIP mostly, Sentinel-2 for about one place in five. */
function withImagery(type: string, data: Record<string, unknown>) {
  if (type !== "check_result" || "image_source" in data) return data;
  const h = [...String(data.place_id)].reduce((a, ch) => (a * 31 + ch.charCodeAt(0)) >>> 0, 7);
  return h % 5 === 0
    ? { ...data, image_source: "sentinel2", image_gsd_m: 10 }
    : { ...data, image_source: "naip", image_gsd_m: 0.6 };
}

/** Mock seconds per recorded second: a recorded 83 s search plays in ~28 s. */
export const SPEED = 3;
const iso = (ms: number) => new Date(ms).toISOString();

/** Texas and Benelux keep the recorded run but its scope is theirs, outline included (made by region_outlines). */
function withOutline<E extends { type: string; data: unknown }>(e: E, text: string): E {
  const t = text.toLowerCase();
  const over = /texas/.test(t) ? outlines.texas : /benelux/.test(t) ? outlines.benelux : null;
  if (!over || e.type !== "scope") return e;
  const d = e.data as { scope: object };
  return { ...e, data: { ...d, scope: { ...d.scope, ...over } } };
}

/** Years in the message turn the recorded run into an older-year search ("golf courses in Massachusetts in 2019") or a
 * change search ("... built between 2018 and 2024"; "lost", "gone" or "removed" for things that went), so the map's
 * year slider can be tried: the scope and rounds carry the years (agent_schemas RoundData year_from, direction). */
export function withYears<E extends { type: string; data: unknown }>(e: E, text: string): E {
  const years = [...new Set([...text.matchAll(/\b(20(?:1[7-9]|2[0-4]))\b/g)].map((m) => Number(m[1])))].sort(
    (a, b) => a - b,
  );
  if (!years.length || (e.type !== "round" && e.type !== "scope")) return e;
  const year = years.at(-1)!;
  if (e.type === "scope") {
    const d = e.data as { scope: object };
    return { ...e, data: { ...d, scope: { ...d.scope, year } } };
  }
  const change =
    years.length > 1
      ? { year_from: years[0], direction: /\b(lost|gone|removed|disappeared)\b/i.test(text) ? "lost" : "gained" }
      : {};
  return { ...e, data: { ...(e.data as object), year, ...change } };
}

/** A fixture's events with their offsets in ms. Events of the same recorded second spread evenly over it, so thinking
 * streams word by word instead of a second at a time. */
export function timeline(name: FixtureName) {
  const events = FIXTURES[name]!.events;
  const t0 = Date.parse(events[0]!.at);
  const bySecond = new Map<number, number>();
  for (const e of events) bySecond.set(Date.parse(e.at), (bySecond.get(Date.parse(e.at)) ?? 0) + 1);
  const seen = new Map<number, number>();
  return events.map((e) => {
    const s = Date.parse(e.at);
    const i = seen.get(s) ?? 0;
    seen.set(s, i + 1);
    return { ...e, data: withImagery(e.type, e.data), ms: (s - t0 + (1000 * i) / bySecond.get(s)!) / SPEED };
  });
}

/** The job as GET /jobs/{id} shows it `now`: the events played so far after seq `after`. */
export function jobView(j: MockJob2, now: number, after = 0): S["Job"] {
  const elapsed = Math.min(now - j.created, j.cancelled_at ?? Infinity);
  const all = timeline(j.fixture).map((e) => withYears(withOutline(e, j.text), j.text));
  let shown = all.filter((e) => e.ms <= elapsed);
  if (j.cancelled_at !== undefined && !shown.some((e) => e.type === "final")) {
    // Stopped: the agent ends with kind cancelled (the real one first finishes its current step).
    const cost = [...shown].reverse().find((e) => e.type === "cost")?.data.message_usd ?? null;
    const end = { seq: 0, at: "", ms: j.cancelled_at };
    shown = [
      ...shown,
      { ...end, type: "final", data: { kind: "cancelled", text: "Stopped.", new_search: false, cost_usd: cost } },
      { ...end, type: "status", data: { phase: "cancelled", detail: null } },
    ];
  }
  const events = shown.map((e, i) => ({ seq: i + 1, type: e.type, at: iso(j.created + e.ms), data: e.data }));
  const phase = [...events].reverse().find((e) => e.type === "status")?.data.phase as string | undefined;
  const status = (
    ["done", "failed", "cancelled"].includes(phase ?? "") ? phase : events.length > 1 ? "running" : "queued"
  ) as S["JobStatus"];
  const cost = [...events].reverse().find((e) => e.type === "cost")?.data.message_usd as number | undefined;
  return {
    job_id: j.job_id,
    conversation_id: j.chat_id,
    client_msg_id: j.client_msg_id,
    text: j.text,
    status,
    created_at: iso(j.created),
    updated_at: iso(j.created + (shown.at(-1)?.ms ?? 0)),
    last_seq: events.length,
    events: events.filter((e) => e.seq > after),
    cost_usd: cost ?? null,
  };
}

/** POST /jobs: a new job (and the chat, when it is new). */
export function startJob(st: MockState, body: S["JobCreate"], now: number): MockJob2 {
  const chat = (st.chats[body.conversation_id] ??= {
    id: body.conversation_id,
    title: body.text.slice(0, 60),
    created: now,
    updated: now,
    jobs: [],
  });
  const followUp = chat.jobs.some((id) => st.jobs[id]?.fixture === "golf" || st.jobs[id]?.fixture === "places-500");
  const j: MockJob2 = {
    job_id: crypto.randomUUID().replaceAll("-", ""),
    chat_id: chat.id,
    client_msg_id: body.client_msg_id,
    text: body.text,
    fixture: pickFixture(body.text, followUp),
    created: now,
  };
  st.jobs[j.job_id] = j;
  chat.jobs.push(j.job_id);
  chat.updated = now;
  return j;
}

/** POST /jobs/{id}/cancel: the job stops where it is (a finished one stays as it was). */
export function cancel(j: MockJob2, now: number): S["JobCancelled"] {
  const v = jobView(j, now);
  const ended = v.events.some((e) => e.type === "final");
  if (!ended && (v.status === "queued" || v.status === "running")) j.cancelled_at = now - j.created;
  return { job_id: j.job_id, status: jobView(j, now).status };
}

const summary = (c: MockChat, st: MockState): S["ChatSummary"] => {
  const last = st.jobs[c.jobs.at(-1) ?? ""];
  const searches = last && timeline(last.fixture).filter((e) => e.type === "searches");
  return {
    id: c.id,
    title: c.title,
    active_search_id: (searches?.at(-1)?.data.active_search_id as string | null | undefined) ?? null,
    created_at: iso(c.created),
    updated_at: iso(c.updated),
  };
};

export function listChats(st: MockState): S["ChatList"] {
  const chats = Object.values(st.chats).filter((c) => !c.deleted);
  chats.sort((a, b) => b.updated - a.updated);
  return { chats: chats.map((c) => summary(c, st)), next_before: null };
}

/** GET /chats/{id}: the messages (user, then agent, per job) and the searches as the last shown round left them. */
export function chatDetail(st: MockState, id: string, now: number): S["ChatDetail"] | null {
  const c = st.chats[id];
  if (!c || c.deleted) return null;
  const messages: S["Message"][] = [];
  const searches = new Map<string, S["SearchDetail"]>();
  for (const jid of c.jobs) {
    const j = st.jobs[jid]!;
    const v = jobView(j, now);
    const final = v.events.find((e) => e.type === "final")?.data as S["FinalData"] | undefined;
    const base = { chat_id: c.id, job_id: j.job_id, created_at: iso(j.created) };
    messages.push({ ...base, id: j.client_msg_id, role: "user", text: j.text, status: "done" });
    messages.push({
      ...base,
      id: `${j.job_id.slice(0, 8)}-0000-4000-8000-${j.job_id.slice(0, 12)}`,
      role: "agent",
      text: final?.text ?? "",
      search_id: final?.search_id ?? null,
      status: v.status,
      kind: final?.kind ?? null,
      reason_code: final?.reason_code ?? null,
      cost_usd: v.cost_usd ?? null,
      finished_at: final ? v.updated_at : null,
    });
    for (const e of v.events) {
      const d = e.data as Record<string, unknown>;
      // A recorded follow-up may name its search only in its rounds (the fixtures are separate recordings).
      const named =
        e.type === "searches"
          ? (d as S["SearchesData"]).searches
          : e.type === "round"
            ? [{ id: String(d.search_id), handle: `s${searches.size + 1}`, title: j.text }]
            : [];
      for (const s of named)
        if (!searches.has(s.id))
          searches.set(s.id, {
            search: {
              id: s.id,
              chat_id: c.id,
              handle: s.handle,
              title: s.title,
              year: 2025,
              time_kind: "newest",
              potential_results: 100,
              rounds: 0,
              shown: 0,
              schema_version: 1,
              created_at: e.at,
              updated_at: e.at,
            },
          });
      const sd = searches.get(String(d.search_id));
      if (!sd) continue;
      if (e.type === "scope") sd.scope = (d as S["ScopeData"]).scope;
      if (e.type === "round") sd.search.rounds = (d as S["RoundData"]).n;
      if (e.type === "show") {
        sd.shown = d as S["ShowData"];
        sd.search.shown = (d as S["ShowData"]).place_ids.length;
      }
    }
  }
  return { chat: summary(c, st), messages, searches: [...searches.values()] };
}

/** GET /steps/{id}: a step's full input and output, from its tool_start / tool_end events. */
export function stepDetail(st: MockState, id: string): S["StepDetail"] | null {
  for (const j of Object.values(st.jobs)) {
    const events = FIXTURES[j.fixture]!.events;
    const start = events.find((e) => e.type === "tool_start" && e.data.step_id === id);
    if (!start) continue;
    const end = events.find((e) => e.type === "tool_end" && e.data.step_id === id);
    const between = events.filter(
      (e) => e.seq > start.seq && (!end || e.seq < end.seq) && !["thinking", "cost", "status"].includes(e.type),
    );
    return {
      step: {
        id,
        job_id: j.job_id,
        user_id: "u-dev",
        chat_id: j.chat_id,
        seq: start.seq,
        kind: "tool_call",
        name: String(start.data.tool),
        input: (start.data.input as Record<string, unknown>) ?? {},
        // The full output, as the tool returned it to the model (made up from the events it sent to the app).
        output: end
          ? {
              status: end.data.status,
              summary: end.data.summary,
              next: end.data.next,
              events: between.map((e) => ({ type: e.type, data: e.data })),
            }
          : null,
        summary: String(end?.data.summary ?? ""),
        status: (end?.data.status as S["ToolStatus"] | undefined) ?? null,
        started_at: start.at,
        ms: (end?.data.ms as number | undefined) ?? null,
      },
    };
  }
  return null;
}

/** A state with three earlier chats, all finished: a search with a follow-up, a question, a can't-answer. */
export function seedState(now: number): MockState {
  const st: MockState = { chats: {}, jobs: {} };
  const seed = (chat: string, text: string, ago: number) => {
    const j = startJob(st, { conversation_id: chat, client_msg_id: crypto.randomUUID(), text }, now - ago);
    st.chats[chat]!.updated = now - ago;
    return j;
  };
  seed("0c9f6a52-6a1e-4c55-9d43-1d1b2b0b6f01", "golf courses in Massachusetts", 26 * 3600_000);
  seed("0c9f6a52-6a1e-4c55-9d43-1d1b2b0b6f01", "half of these are just parks", 25 * 3600_000);
  seed("4e2d1c0b-7a6f-4e5d-8c3b-2a1f0e9d8c02", "golf courses in Georgia", 3 * 86_400_000);
  seed("9b8a7f6e-5d4c-4b3a-9291-807f6e5d4c03", "solar farms in Kenya", 9 * 86_400_000);
  return st;
}

/** The files the report fixture wrote (made by the real builders, scripts/gen_v2_fixtures.py), by name. */
const FILE_BYTES: Record<string, () => Uint8Array<ArrayBuffer>> = {
  "earthgrep-golf-courses-round-1.pdf": () => dataUrlBytes(reportPdf),
  "earthgrep-golf-courses-round-1.csv": () => new TextEncoder().encode(reportCsv) as Uint8Array<ArrayBuffer>,
};

/** A PDF imported with ?inline arrives as a base64 data URL. */
function dataUrlBytes(url: string): Uint8Array<ArrayBuffer> {
  const [head = "", body = ""] = url.split(",", 2);
  const text = head.endsWith(";base64") ? atob(body) : decodeURIComponent(body);
  return Uint8Array.from(text, (c) => c.charCodeAt(0));
}

/** GET /chats/{id}/files/{file_id}: a file a recorded job announced (any chat: the fixtures are separate recordings). */
export function fileDownload(fileId: string): { name: string; type: string; bytes: Uint8Array<ArrayBuffer> } | null {
  for (const fx of Object.values(FIXTURES)) {
    const e = fx.events.find((x) => x.type === "file" && x.data.file_id === fileId);
    const name = e && String(e.data.name);
    const bytes = name ? FILE_BYTES[name] : undefined;
    if (name && bytes) return { name, type: String(e.data.media_type), bytes: bytes() };
  }
  return null;
}
