import { describe, expect, it } from "vitest";
import { ApiError, NetworkError, SessionExpired } from "../api/client";
import { assessorClient, csvUrl, filterQuery, NO_FILTERS } from "./api";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function client(reply: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: { url: string; init: RequestInit }[] = [];
  const api = assessorClient(async (input, init = {}) => {
    calls.push({ url: String(input), init });
    return reply(String(input), init);
  });
  return { api, calls };
}

describe("assessor API client", () => {
  it("asks the contract's URLs on the page's own origin", async () => {
    const { api, calls } = client(() => json({ items: [] }));
    await api.suggest("12 main st");
    await api.at(-70.2962, 41.6525);
    await api.search("pools in hyannis");
    await api.changes(
      {
        ...NO_FILTERS,
        kinds: ["pool", "deck"],
        town_id: 20,
        village: "Hyannis",
        min_area: 200,
        level: "likely",
        review: "none",
        sort: "size",
      },
      50,
    );
    await api.getProperty("F_977391_2719529");
    expect(calls.map((c) => c.url)).toEqual([
      "/api/v1/assessor/suggest?q=12+main+st&limit=8",
      "/api/v1/assessor/at?lon=-70.2962000&lat=41.6525000",
      "/api/v1/assessor/search?q=pools+in+hyannis",
      "/api/v1/assessor/changes?kinds=pool%2Cdeck&town_id=20&village=Hyannis&min_area=200&level=likely&review=none&sort=size&limit=50&offset=50",
      "/api/v1/assessor/properties/F_977391_2719529",
    ]);
    expect(calls.every((c) => c.url.startsWith("/api/v1/assessor/"))).toBe(true);
    expect((calls[0].init.headers as Record<string, string>)["X-Earthgrep-Client"]).toBe("web/1");
    expect(calls[0].init.credentials).toBe("same-origin");
  });
  it("leaves empty filters out, and the CSV link carries the same filters", () => {
    expect(Object.values(filterQuery(NO_FILTERS)).every((v) => v === null)).toBe(true);
    expect(csvUrl(NO_FILTERS)).toBe("/api/v1/assessor/changes.csv");
    expect(csvUrl({ ...NO_FILTERS, kinds: ["pool"], review: "confirmed" })).toBe(
      "/api/v1/assessor/changes.csv?kinds=pool&review=confirmed",
    );
  });
  it("saves a review with PUT, and null clears it", async () => {
    const { api, calls } = client(() => json(null));
    await api.putReview("F_1_2", null, "");
    expect(calls[0].init.method).toBe("PUT");
    expect(calls[0].init.body).toBe('{"status":null,"note":""}');
    // every write needs this header (CONTRACT.md, "As built"); without it the API answers 422
    expect((calls[0].init.headers as Record<string, string>)["X-Earthgrep-Client"]).toBe("web/1");
    expect((calls[0].init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });
  it("an HTML page or a 401 is an ended session", async () => {
    const html = client(() => new Response("<!doctype html>", { headers: { "Content-Type": "text/html" } }));
    await expect(html.api.getMeta()).rejects.toBeInstanceOf(SessionExpired);
    const unauth = client(() => json({ error: { code: "unauthenticated", message: "Sign in." } }, 401));
    await expect(unauth.api.getMeta()).rejects.toBeInstanceOf(SessionExpired);
  });
  it("503 is the release not being there, with or without a JSON body", async () => {
    const a = client(() => json({ error: { code: "assessor_unavailable", message: "No release." } }, 503));
    await expect(a.api.getMeta()).rejects.toMatchObject({ status: 503, message: "No release." });
    const b = client(
      () => new Response("Service Unavailable", { status: 503, headers: { "Content-Type": "text/plain" } }),
    );
    const e = await b.api.getMeta().catch((x: unknown) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect((e as ApiError).status).toBe(503);
  });
  it("no answer at all is a network error; an abort stays an abort", async () => {
    const down = client(() => {
      throw new TypeError("Failed to fetch");
    });
    await expect(down.api.getMeta()).rejects.toBeInstanceOf(NetworkError);
    const gone = client(() => {
      throw new DOMException("Aborted", "AbortError");
    });
    await expect(gone.api.getMeta()).rejects.toMatchObject({ name: "AbortError" });
  });
});
