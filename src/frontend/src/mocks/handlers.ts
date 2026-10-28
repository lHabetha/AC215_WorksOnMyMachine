// The mock backend (MSW), answering /api/v1 exactly as docs/ms2/api/openapi.yaml says, in the browser only and only
// when VITE_USE_MOCKS=true (frontend-contract 5). Password: "dev".
import { http, HttpResponse, type HttpResponseResolver } from "msw";
import concepts from "./fixtures/concepts.json";
import health from "./fixtures/health.json";
import regions from "./fixtures/regions.json";
import { outcome, type Outcome } from "./scenarios";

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
      const j = jobs.get(String(params.jobId));
      if (!j) return err(404, "not_found", "There is no such search, or it has expired.");
      const after = Number(new URL(request.url).searchParams.get("after") ?? 0);
      return HttpResponse.json(view(j, Number.isFinite(after) ? after : 0));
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
