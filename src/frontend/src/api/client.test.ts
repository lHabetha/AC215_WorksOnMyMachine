// How answers from the API become values or errors (frontend-contract 4.1, 4.2, 4.7).
import { describe, expect, it } from "vitest";
import { ApiError, apiClient, fetchFile, NetworkError, SessionExpired } from "./client";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const err = (status: number, code: string, extra: Record<string, unknown> = {}) =>
  json(status, { error: { code, message: `${code}!`, retry_after_s: null, details: {}, ...extra } });

function client(answer: (req: Request) => Response | Promise<Response>) {
  const seen: Request[] = [];
  const api = apiClient("http://app.test/api/v1", async (req) => {
    seen.push(req);
    return answer(req);
  });
  return { api, seen };
}

describe("api client", () => {
  it("sends the client header and asks for only the new events", async () => {
    const { api, seen } = client(() => json(200, { authenticated: true, expires_at: null }));
    await api.getSession();
    await api.getJob("j1", 7);
    expect(seen[0]!.headers.get("X-Earthgrep-Client")).toBe("web/1");
    expect(new URL(seen[1]!.url).pathname).toBe("/api/v1/jobs/j1");
    expect(new URL(seen[1]!.url).searchParams.get("after")).toBe("7");
  });

  it("calls the API key routes with the client header", async () => {
    const { api, seen } = client((req) =>
      req.method === "DELETE" ? new Response(null, { status: 204 }) : json(req.method === "POST" ? 201 : 200, {}),
    );
    await api.getApiKey();
    await api.createApiKey();
    await api.deleteApiKey();
    expect(seen.map((r) => `${r.method} ${new URL(r.url).pathname}`)).toEqual([
      "GET /api/v1/api-key",
      "POST /api/v1/api-key",
      "DELETE /api/v1/api-key",
    ]);
    expect(seen[1]!.headers.get("X-Earthgrep-Client")).toBe("web/1");
    expect(seen[2]!.headers.get("X-Earthgrep-Client")).toBe("web/1");
  });

  it("calls the v2 chat, cancel and step routes", async () => {
    const { api, seen } = client((req) =>
      req.method === "DELETE" ? new Response(null, { status: 204 }) : json(200, {}),
    );
    await api.listChats("2026-10-29T18:00:00Z");
    await api.getChat("c1");
    await api.renameChat("c1", "Golf");
    await api.deleteChat("c1");
    await api.cancelJob("j1");
    await api.getStep("s1");
    expect(seen.map((r) => `${r.method} ${new URL(r.url).pathname}`)).toEqual([
      "GET /api/v1/chats",
      "GET /api/v1/chats/c1",
      "PATCH /api/v1/chats/c1",
      "DELETE /api/v1/chats/c1",
      "POST /api/v1/jobs/j1/cancel",
      "GET /api/v1/steps/s1",
    ]);
    expect(new URL(seen[0]!.url).searchParams.get("before")).toBe("2026-10-29T18:00:00Z");
    expect(await seen[2]!.json()).toEqual({ title: "Golf" });
    expect(seen[4]!.headers.get("X-Earthgrep-Client")).toBe("web/1");
  });

  it("accepts an empty 204", async () => {
    const { api } = client(() => new Response(null, { status: 204 }));
    await expect(api.signIn("a@b.co", "pw")).resolves.toBeUndefined();
  });

  it("treats 401 as a lost session, except a wrong password", async () => {
    await expect(client(() => err(401, "unauthenticated")).api.listConcepts()).rejects.toBeInstanceOf(SessionExpired);
    const wrong = client(() => err(401, "invalid_password")).api.signIn("a@b.co", "pw");
    await expect(wrong).rejects.toMatchObject({ status: 401, code: "invalid_password" });
    await expect(wrong).rejects.not.toBeInstanceOf(SessionExpired);
  });

  it("treats an HTML page or a redirect as a lost session", async () => {
    const html = client(() => new Response("<!doctype html>", { headers: { "Content-Type": "text/html" } }));
    await expect(html.api.getHealth()).rejects.toBeInstanceOf(SessionExpired);
    const redirect = client(() => Response.redirect("http://app.test/login", 302));
    await expect(redirect.api.getHealth()).rejects.toBeInstanceOf(SessionExpired);
  });

  it("keeps code, retry_after_s and details of a refusal", async () => {
    const { api } = client(() => err(429, "rate_limited", { retry_after_s: 20, details: { limit: 30 } }));
    const e = await api.createJob({ text: "x", conversation_id: "c", client_msg_id: "m" }).catch((x: unknown) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect(e).toMatchObject({ status: 429, code: "rate_limited", retryAfterS: 20, details: { limit: 30 } });
  });

  it("names a 5xx without a body", async () => {
    const { api } = client(() => json(500, {}));
    await expect(api.getHealth()).rejects.toMatchObject({ status: 500, code: "internal" });
  });

  it("turns a failed fetch into a network error", async () => {
    const { api } = client(() => {
      throw new TypeError("Failed to fetch");
    });
    await expect(api.getHealth()).rejects.toBeInstanceOf(NetworkError);
  });
});

describe("fetchFile", () => {
  const url = "/api/v1/chats/c1/files/f1";

  it("returns the file and sends the client header", async () => {
    let seen: RequestInit | undefined;
    const blob = await fetchFile(url, async (_, init) => {
      seen = init;
      return new Response("%PDF-1.3", { headers: { "Content-Type": "application/pdf" } });
    });
    expect(await blob.text()).toBe("%PDF-1.3");
    expect(new Headers(seen?.headers).get("X-Earthgrep-Client")).toBe("web/1");
  });

  it("turns errors into ApiError, SessionExpired or NetworkError", async () => {
    await expect(fetchFile(url, async () => err(404, "not_found"))).rejects.toMatchObject({ status: 404 });
    await expect(fetchFile(url, async () => err(401, "unauthenticated"))).rejects.toBeInstanceOf(SessionExpired);
    await expect(fetchFile(url, async () => Promise.reject(new TypeError("x")))).rejects.toBeInstanceOf(NetworkError);
    await expect(fetchFile("https://evil.test/x")).rejects.toBeInstanceOf(ApiError);
  });
});
