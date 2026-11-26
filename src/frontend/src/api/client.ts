// The only way the app talks to the backend: relative /api/v1 URLs on the page's own origin (the HttpOnly session
// cookie rides along), typed from docs/ms2/api/openapi.yaml. Every request carries X-Earthgrep-Client. A reply that
// is not JSON (an HTML page from a redirect) or a redirect itself means the session is gone (frontend-contract 4.7).
import createClient, { type ClientOptions, type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Job = Schemas["Job"];
export type JobEvent = Schemas["Event"];
export type JobStatus = Schemas["JobStatus"];
export type ErrorBody = Schemas["ErrorBody"];
export type Site = Schemas["Site"];
export type ResultsData = Schemas["ResultsData"];
export type PlanData = Schemas["PlanData"];
export type MessageData = Schemas["MessageData"];
export type StatusData = Schemas["StatusData"];
export type Concept = Schemas["Concept"];
export type Region = Schemas["Region"];
export type Health = Schemas["Health"];
export type Session = Schemas["Session"];
export type UserInfo = Schemas["UserInfo"];
export type InviteInfo = Schemas["InviteInfo"];
export type InviteCreated = Schemas["InviteCreated"];
export type SessionFeatures = Schemas["SessionFeatures"];
export type ChatSummary = Schemas["ChatSummary"];
export type AgentName = Schemas["AgentName"];
export type ChatDetail = Schemas["ChatDetail"];
export type ChatMessage = Schemas["Message"];
export type Step = Schemas["Step"];

// The agent's own events, as docs/ms2/agent-contracts.md ("Events") defines them. openapi.yaml 1.0.0 lets their data
// be any object; these types stand in until the contract names them (the 1.1.0 proposal adds the same four schemas).
export interface ToolData {
  name: string;
  summary: string;
  ms?: number | null;
}
export interface Seed {
  id: string;
  name?: string | null;
  lon: number;
  lat: number;
  source: string; // osm | wikidata | web | ... (more may be added)
  kept: boolean;
  reason?: string | null;
  chip_id?: string | null;
}
export interface SeedsData {
  seeds: Seed[];
}
export interface CheckData {
  site_id: string;
  status: string; // confirmed | rejected | uncertain (more may be added)
  confidence?: number | null;
  reason?: string | null;
  chip_id?: string | null;
}

const CLIENT = { "X-Earthgrep-Client": "web/1" } as const;
const BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryAfterS: number | null = null,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

/** No valid session: go to /try (keeping the draft). */
export class SessionExpired extends ApiError {
  constructor(message = "Your session has ended. Sign in again.") {
    super(401, "unauthenticated", message);
  }
}

/** The request did not reach the API (offline, DNS, the server down hard). */
export class NetworkError extends Error {}

const sessionCheck: Middleware = {
  onResponse({ response }) {
    if (response.type === "opaqueredirect" || response.status === 0) throw new SessionExpired();
    const json = (response.headers.get("content-type") ?? "").includes("application/json");
    if (response.status !== 204 && !json) throw new SessionExpired();
    return response;
  },
};

type Result<T> = { data?: T; error?: unknown; response: Response };

async function call<T>(request: Promise<Result<T>>): Promise<T> {
  let r: Result<T>;
  try {
    r = await request;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new NetworkError(e instanceof Error ? e.message : String(e));
  }
  if (r.response.ok) return r.data as T;
  const body = (r.error as { error?: ErrorBody } | undefined)?.error;
  if (r.response.status === 401 && body?.code !== "invalid_password") throw new SessionExpired(body?.message);
  throw new ApiError(
    r.response.status,
    body?.code ?? "internal",
    body?.message ?? `The server answered ${r.response.status}.`,
    body?.retry_after_s ?? null,
    body?.details ?? {},
  );
}

/** Every call the app makes; `baseUrl` and `fetch` differ only in tests. */
export function apiClient(baseUrl = BASE, fetch?: ClientOptions["fetch"]) {
  const api = createClient<paths>({ baseUrl, credentials: "same-origin", redirect: "manual", headers: CLIENT, fetch });
  api.use(sessionCheck);
  return {
    getHealth: () => call(api.GET("/health")),
    getSession: () => call(api.GET("/session")),
    signIn: (email: string, password: string) =>
      call(api.POST("/session", { body: { email, password }, params: { header: CLIENT } })),
    signOut: () => call(api.DELETE("/session", { params: { header: CLIENT } })),
    setupFirstAdmin: (body: Schemas["SetupCreate"]) =>
      call(api.POST("/session/setup", { body, params: { header: CLIENT } })),
    signup: (body: Schemas["SignupCreate"]) => call(api.POST("/session/signup", { body, params: { header: CLIENT } })),
    forgotPassword: (email: string) =>
      call(api.POST("/session/forgot", { body: { email }, params: { header: CLIENT } })),
    // API 1.3.11: the mailed verify link, and "Send the link again".
    verifyEmail: (token: string) => call(api.POST("/session/verify", { body: { token }, params: { header: CLIENT } })),
    resendVerifyEmail: () => call(api.POST("/session/verify/resend", { params: { header: CLIENT } })),
    getUsage: (before?: string) => call(api.GET("/usage", { params: { query: { before } } })),
    // API 1.3.12: the account's API key (the agent API itself takes the key, not the session).
    getApiKey: () => call(api.GET("/api-key")),
    createApiKey: () => call(api.POST("/api-key", { params: { header: CLIENT } })),
    deleteApiKey: () => call(api.DELETE("/api-key", { params: { header: CLIENT } })),
    getInvite: (token: string) => call(api.GET("/invites/{token}", { params: { path: { token } } })),
    acceptInvite: (token: string, body: Schemas["InviteAccept"]) =>
      call(api.POST("/invites/{token}/accept", { body, params: { path: { token }, header: CLIENT } })),
    createInvite: (body: Schemas["InviteCreate"]) => call(api.POST("/invites", { body, params: { header: CLIENT } })),
    listUsers: () => call(api.GET("/users")),
    updateUser: (userId: string, body: Schemas["UserUpdate"]) =>
      call(api.PATCH("/users/{user_id}", { body, params: { path: { user_id: userId }, header: CLIENT } })),
    listConcepts: () => call(api.GET("/concepts")),
    listRegions: () => call(api.GET("/regions")),
    createJob: (body: Schemas["JobCreate"]) => call(api.POST("/jobs", { body, params: { header: CLIENT } })),
    getJob: (jobId: string, after: number, signal?: AbortSignal) =>
      call(api.GET("/jobs/{job_id}", { params: { path: { job_id: jobId }, query: { after } }, signal })),
    // v2 (API 1.3): chats on the server, Stop, and a process step's full input and output.
    listChats: (before?: string) => call(api.GET("/chats", { params: { query: before ? { before } : {} } })),
    getChat: (chatId: string, signal?: AbortSignal) =>
      call(api.GET("/chats/{chat_id}", { params: { path: { chat_id: chatId } }, signal })),
    renameChat: (chatId: string, title: string) =>
      call(api.PATCH("/chats/{chat_id}", { body: { title }, params: { path: { chat_id: chatId }, header: CLIENT } })),
    deleteChat: (chatId: string) =>
      call(api.DELETE("/chats/{chat_id}", { params: { path: { chat_id: chatId }, header: CLIENT } })),
    cancelJob: (jobId: string) =>
      call(api.POST("/jobs/{job_id}/cancel", { params: { path: { job_id: jobId }, header: CLIENT } })),
    // "Show results again" (API 1.3.8): a job that sends an old message's results as events again.
    replayJob: (jobId: string) =>
      call(api.POST("/jobs/{job_id}/replay", { params: { path: { job_id: jobId }, header: CLIENT } })),
    getStep: (stepId: string) => call(api.GET("/steps/{step_id}", { params: { path: { step_id: stepId } } })),
  };
}

export const {
  getHealth,
  getSession,
  signIn,
  signOut,
  setupFirstAdmin,
  signup,
  forgotPassword,
  verifyEmail,
  resendVerifyEmail,
  getUsage,
  getApiKey,
  createApiKey,
  deleteApiKey,
  getInvite,
  acceptInvite,
  createInvite,
  listUsers,
  updateUser,
  listConcepts,
  listRegions,
  createJob,
  getJob,
  listChats,
  getChat,
  renameChat,
  deleteChat,
  cancelJob,
  replayJob,
  getStep,
} = apiClient();

/** The aerial image the agent looked at; an <img> fetches it with the session cookie. */
export const chipUrl = (chipId: string) => `${BASE}/chips/${encodeURIComponent(chipId)}`;

/** A file the agent wrote (GET /chats/{chat_id}/files/{file_id}: the `file` event's url), fetched with the session
 * so the card can say what went wrong. Not through openapi-fetch: the reply is the file, not JSON. */
export async function fetchFile(url: string, fetchFn: typeof fetch = fetch): Promise<Blob> {
  if (!url.startsWith(`${BASE}/chats/`)) throw new ApiError(400, "bad_request", "Not a file of this app.");
  let r: Response;
  try {
    r = await fetchFn(url, { credentials: "same-origin", redirect: "manual", headers: CLIENT });
  } catch (e) {
    throw new NetworkError(e instanceof Error ? e.message : String(e));
  }
  if (r.type === "opaqueredirect" || r.status === 0 || r.status === 401) throw new SessionExpired();
  if (r.ok) return r.blob();
  const body = ((await r.json().catch(() => null)) as { error?: ErrorBody } | null)?.error;
  throw new ApiError(r.status, body?.code ?? "internal", body?.message ?? `The server answered ${r.status}.`);
}
