// The mock backend (MSW), answering /api/v1 exactly as docs/ms2/api/openapi.yaml says, in the browser only and only
// when VITE_USE_MOCKS=true (frontend-contract 5). Password: "dev".
import { http, HttpResponse, type HttpResponseResolver } from "msw";
import concepts from "./fixtures/concepts.json";
import health from "./fixtures/health.json";
import regions from "./fixtures/regions.json";
import { assessorHandlers } from "./assessor/handlers";
import { outcome, type Outcome } from "./scenarios";
import {
  cancel,
  chatDetail,
  fileDownload,
  jobView,
  listChats,
  seedState,
  startJob,
  stepDetail,
  type MockState,
} from "./v2";

const API = "/api/v1";
const store = {
  get(key: string) {
    try {
      return sessionStorage.getItem(`eg.mock.${key}`);
    } catch {
      return null;
    }
  },
  set(key: string, value: string | null) {
    try {
      if (value === null) sessionStorage.removeItem(`eg.mock.${key}`);
      else sessionStorage.setItem(`eg.mock.${key}`, value);
    } catch {
      // mocks without storage forget on reload
    }
  },
};

/** Dev panel switch: the next /api answer is an HTML page, as when a proxy redirects to a login, and the session ends. */
export const expiredSession = {
  get: () => store.get("expired") === "1",
  set: (on: boolean) => store.set("expired", on ? "1" : null),
};

/** The v2 harness (API 1.3 chats and events): on for /app2, or switched on for every page. */
export const v2Harness = {
  get: () => store.get("harness") === "v2" || location.pathname.startsWith("/app2"),
  set: (on: boolean) => store.set("harness", on ? "v2" : null),
};
/** The v2 chats and jobs, kept for this tab (sessionStorage), seeded with three finished chats. */
function v2State(): MockState {
  try {
    const raw = store.get("v2");
    if (raw) return JSON.parse(raw) as MockState;
  } catch {
    // broken: start again
  }
  const st = seedState(Date.now());
  saveV2(st);
  return st;
}
const saveV2 = (st: MockState) => store.set("v2", JSON.stringify(st));
const FEATURES = {
  harness: "v2",
  show_cost: true,
  process_detail: "full",
  thinking_display: "summarized",
  polygons: true,
  lr: true,
} as const;

interface MockJob {
  job_id: string;
  conversation_id: string;
  client_msg_id: string;
  text: string;
  created: number;
  outcome: Extract<Outcome, { kind: "job" }>;
}
const jobs = new Map<string, MockJob>();
const byMessage = new Map<string, string>();
let attempts = 0;

const err = (status: number, code: string, message: string, extra: Record<string, unknown> = {}) =>
  HttpResponse.json({ error: { code, message, retry_after_s: null, details: {}, ...extra } }, { status });
const signedIn = () => store.get("session") === "1";
const iso = (ms: number) => new Date(Math.floor(ms / 1000) * 1000).toISOString().replace(".000Z", "Z");

/** Wraps a handler: the expired-session switch, then the session check. */
function guard(resolver: HttpResponseResolver, open = false): HttpResponseResolver {
  return (info) => {
    if (expiredSession.get()) {
      expiredSession.set(false);
      store.set("session", null);
      return new HttpResponse("<!doctype html><title>Sign in</title>", { headers: { "Content-Type": "text/html" } });
    }
    if (!open && !signedIn()) return err(401, "unauthenticated", "Sign in to use Earthgrep.");
    return resolver(info);
  };
}

function view(j: MockJob, after: number) {
  const elapsed = Date.now() - j.created;
  const visible = j.outcome.steps.filter((s) => s.at <= elapsed);
  const events = visible.map((s, i) => ({ seq: i + 1, type: s.type, at: iso(j.created + s.at), data: s.data }));
  const finished = visible.length === j.outcome.steps.length;
  return {
    job_id: j.job_id,
    conversation_id: j.conversation_id,
    client_msg_id: j.client_msg_id,
    text: j.text,
    status: finished ? j.outcome.status : visible.length > 1 ? "running" : "queued",
    created_at: iso(j.created),
    updated_at: iso(j.created + (visible.at(-1)?.at ?? 0)),
    last_seq: events.length,
    events: events.filter((e) => e.seq > after),
  };
}

/** A small fake aerial image, so the chip panels have something to show. */
async function chip(id: string): Promise<Blob> {
  const c = new OffscreenCanvas(256, 256);
  const g = c.getContext("2d")!;
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  g.fillStyle = `hsl(${90 + (h % 60)}, 25%, 32%)`;
  g.fillRect(0, 0, 256, 256);
  for (let i = 0; i < 40; i++) {
    g.fillStyle = `hsla(${70 + ((h >> (i % 16)) % 80)}, 30%, ${25 + (i % 20)}%, 0.5)`;
    g.fillRect((h * (i + 3)) % 230, (h * (i + 7)) % 230, 12 + (i % 30), 10 + ((i * 7) % 28));
  }
  g.fillStyle = "rgba(11,16,20,0.75)";
  g.fillRect(0, 220, 256, 36);
  g.fillStyle = "#e3ece7";
  g.font = "13px monospace";
  g.fillText(`MOCK ${id}`.slice(0, 32), 8, 243);
  return c.convertToBlob({ type: "image/png" });
}

// The mock's only account; any email signs in with the password "dev".
const DEV_USER = {
  id: "u-dev",
  email: "dev@earthgrep.local",
  name: "Dev",
  role: "admin",
  status: "active",
  created_at: "2026-10-28T12:00:00Z",
  last_login_at: null,
} as const;

export const handlers = [
  ...assessorHandlers(guard), // assessor mode: docs/assessor/CONTRACT.md
  http.get(
    `${API}/health`,
    guard(() => HttpResponse.json(health), true),
  ),
  http.get(
    `${API}/session`,
    guard(
      () =>
        HttpResponse.json({
          authenticated: signedIn(),
          expires_at: signedIn() ? iso(Date.now() + 7 * 86_400_000) : null,
          user: signedIn() ? DEV_USER : null,
          setup_required: false,
          features: signedIn()
            ? {
                ...FEATURES,
                harness: v2Harness.get() ? "v2" : "ms2",
                // sessionStorage "eg.mock.assessor" = "off": a server without an assessor release
                assessor: sessionStorage.getItem("eg.mock.assessor") !== "off",
              }
            : null,
        }),
      true,
    ),
  ),
  http.post(
    `${API}/session`,
    guard(async ({ request }) => {
      if (!request.headers.get("X-Earthgrep-Client")) return err(422, "validation_error", "Missing client header.");
      if (++attempts > 10)
        return err(429, "rate_limited", "Too many attempts. Try again in 30 s.", { retry_after_s: 30 });
      const body = (await request.json()) as { email?: string; password?: string };
      if (body.password !== "dev") return err(401, "invalid_password", "That email or password is not right.");
      attempts = 0;
      store.set("session", "1");
      return new HttpResponse(null, { status: 204 });
    }, true),
  ),
  http.delete(
    `${API}/session`,
    guard(() => {
      store.set("session", null);
      return new HttpResponse(null, { status: 204 });
    }, true),
  ),
  http.get(
    `${API}/concepts`,
    guard(() => HttpResponse.json(concepts)),
  ),
  http.get(
    `${API}/regions`,
    guard(() => HttpResponse.json(regions)),
  ),
  http.post(
    `${API}/jobs`,
    guard(async ({ request }) => {
      if (!request.headers.get("X-Earthgrep-Client")) return err(422, "validation_error", "Missing client header.");
      const body = (await request.json()) as { text?: string; conversation_id?: string; client_msg_id?: string };
      if (!body.text || body.text.length > 500 || !body.conversation_id || !body.client_msg_id)
        return err(422, "validation_error", "Some of what was sent is not valid.", { details: { fields: [] } });
      if (v2Harness.get()) {
        const st = v2State();
        const old = Object.values(st.jobs).find((j) => j.client_msg_id === body.client_msg_id);
        const j = old ?? startJob(st, body as Parameters<typeof startJob>[1], Date.now());
        saveV2(st);
        const v = jobView(j, Date.now());
        const created = {
          job_id: j.job_id,
          status: v.status,
          conversation_id: j.chat_id,
          client_msg_id: j.client_msg_id,
        };
        return HttpResponse.json({ ...created, created_at: v.created_at }, { status: old ? 200 : 202 });
      }
      const known = byMessage.get(body.client_msg_id);
      if (known) {
        const j = jobs.get(known)!;
        const v = view(j, 0);
        return HttpResponse.json(
          {
            job_id: j.job_id,
            status: v.status,
            conversation_id: j.conversation_id,
            client_msg_id: j.client_msg_id,
            created_at: v.created_at,
          },
          { status: 200 },
        );
      }
      const job_id = crypto.randomUUID().replaceAll("-", "");
      const o = outcome(body.text, job_id);
      if (o.kind === "refuse") return HttpResponse.json({ error: o.error }, { status: o.status });
      const j: MockJob = {
        job_id,
        conversation_id: body.conversation_id,
        client_msg_id: body.client_msg_id,
        text: body.text,
        created: Date.now(),
        outcome: o,
      };
      jobs.set(job_id, j);
      byMessage.set(body.client_msg_id, job_id);
      return HttpResponse.json(
        {
          job_id,
          status: "queued",
          conversation_id: j.conversation_id,
          client_msg_id: j.client_msg_id,
          created_at: iso(j.created),
        },
        { status: 202 },
      );
    }),
  ),
  http.get(
    `${API}/jobs/:jobId`,
    guard(({ params, request }) => {
      const after0 = Number(new URL(request.url).searchParams.get("after") ?? 0);
      const j2 = v2State().jobs[String(params.jobId)];
      if (j2) return HttpResponse.json(jobView(j2, Date.now(), Number.isFinite(after0) ? after0 : 0));
      const j = jobs.get(String(params.jobId));
      if (!j) return err(404, "not_found", "There is no such search, or it has expired.");
      const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
      return HttpResponse.json(view(j, Number.isFinite(after) ? after : 0));
    }),
  ),
  http.post(
    `${API}/jobs/:jobId/cancel`,
    guard(({ params }) => {
      const st = v2State();
      const j = st.jobs[String(params.jobId)];
      if (!j) return err(404, "not_found", "There is no such search, or it has expired.");
      const out = cancel(j, Date.now());
      saveV2(st);
      return HttpResponse.json(out, { status: 202 });
    }),
  ),
  http.get(
    `${API}/chats`,
    guard(() => HttpResponse.json(listChats(v2State()))),
  ),
  http.get(
    `${API}/chats/:chatId`,
    guard(({ params }) => {
      const d = chatDetail(v2State(), String(params.chatId), Date.now());
      return d ? HttpResponse.json(d) : err(404, "not_found", "There is no such chat.");
    }),
  ),
  http.patch(
    `${API}/chats/:chatId`,
    guard(async ({ params, request }) => {
      const st = v2State();
      const c = st.chats[String(params.chatId)];
      const title = ((await request.json()) as { title?: string }).title?.trim();
      if (!c || c.deleted) return err(404, "not_found", "There is no such chat.");
      if (!title || title.length > 200) return err(422, "validation_error", "A title needs 1 to 200 characters.");
      c.title = title;
      saveV2(st);
      return HttpResponse.json(listChats(st).chats.find((x) => x.id === c.id));
    }),
  ),
  http.delete(
    `${API}/chats/:chatId`,
    guard(({ params }) => {
      const st = v2State();
      const c = st.chats[String(params.chatId)];
      if (!c || c.deleted) return err(404, "not_found", "There is no such chat.");
      c.deleted = true; // soft delete; a running job stops
      for (const id of c.jobs) cancel(st.jobs[id]!, Date.now());
      saveV2(st);
      return new HttpResponse(null, { status: 204 });
    }),
  ),
  http.get(
    `${API}/usage`,
    guard(() =>
      HttpResponse.json({
        total_usd: 7.2,
        last_7_days_usd: 1.44,
        next_before: null,
        queries: Array.from({ length: 48 }, (_, i) => ({
          query: `made-up query ${i + 1}`,
          created_at: iso(Date.now() - i * 3_600_000),
          cost_usd: 0.15,
        })),
      }),
    ),
  ),
  http.get(
    `${API}/steps/:stepId`,
    guard(({ params }) => {
      const d = stepDetail(v2State(), String(params.stepId));
      return d ? HttpResponse.json(d) : err(404, "not_found", "There is no such step.");
    }),
  ),
  http.get(
    `${API}/chats/:chatId/files/:fileId`,
    guard(({ params }) => {
      const f = fileDownload(String(params.fileId));
      if (!f) return err(404, "not_found", "This file does not exist or was deleted.");
      const headers = { "Content-Type": f.type, "Content-Disposition": `attachment; filename="${f.name}"` };
      return new HttpResponse(f.bytes, { headers });
    }),
  ),
  http.get(
    `${API}/chips/:chipId`,
    guard(
      async ({ params }) =>
        new HttpResponse(await chip(String(params.chipId)), { headers: { "Content-Type": "image/png" } }),
    ),
  ),
];

/** For the fixture test: the job a message would produce once it has run to the end. */
export function finishedJob(text: string) {
  const job_id = "0".repeat(32);
  const o = outcome(text, job_id);
  if (o.kind === "refuse") return { refused: o };
  const j: MockJob = {
    job_id,
    conversation_id: "5f0c2a9e-0d7b-4e57-9a0c-1d2b3c4d5e6f",
    client_msg_id: "b1c2d3e4-f5a6-4b7c-8d9e-0f1a2b3c4d5e",
    text,
    created: Date.now() - 60_000,
    outcome: o,
  };
  return { job: view(j, 0) };
}
