import { afterEach, describe, expect, it, vi } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import { apiClient, markPlace as putMark } from "../api/client";
import { chatDetail, seedState, setMark } from "../mocks/v2";
import { markPlace, marksOf, withMark } from "./marks";
import { getApp2, resetApp2 } from "./store";

vi.mock("../api/client", async (original) => ({
  ...(await original<typeof import("../api/client")>()),
  markPlace: vi.fn(),
}));

const NOW = Date.parse("2026-10-30T12:00:00Z");
const CHAT = "0c9f6a52-6a1e-4c55-9d43-1d1b2b0b6f01";
const round = golf.events.find((e) => e.type === "round")!.data as {
  search_id: string;
  results: { place_id: string; tier: string }[];
};
const SID = round.search_id;
const [P1, P2] = [round.results[0]!.place_id, round.results[1]!.place_id];
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

describe("marks", () => {
  afterEach(resetApp2);

  it("are saved by the mock, answered with the tier after the mark, and read back from the chat", () => {
    const st = seedState(NOW - 1000);
    const yes = setMark(st, SID, P1, "yes", NOW);
    expect(yes).toMatchObject({ mark: "yes", tier: "sure_yes", score: 1 });
    expect(setMark(st, SID, P2, "no", NOW + 1)).toMatchObject({ mark: "no", tier: "sure_no" });
    expect(marksOf(chatDetail(st, CHAT, NOW + 2)!)[SID]).toEqual({
      [P1]: { mark: "yes", tier: "sure_yes" },
      [P2]: { mark: "no", tier: "sure_no" },
    });
    const cleared = setMark(st, SID, P1, "clear", NOW + 3);
    expect(cleared).toMatchObject({ mark: null });
    expect(typeof cleared === "object" && cleared!.tier).toBe(typeof yes === "object" && yes!.haiku_tier);
    expect(Object.keys(marksOf(chatDetail(st, CHAT, NOW + 4)!)[SID]!)).toEqual([P2]);
  });

  it("are refused for a place the search never listed, or a mark that is not yes, no or clear", () => {
    const st = seedState(NOW);
    expect(setMark(st, SID, "not-a-place", "yes", NOW)).toBeNull();
    expect(setMark(st, SID, P1, "maybe", NOW)).toBe("invalid");
  });

  it("set and clear one place", () => {
    const m = withMark({}, "s", "a", { mark: "yes", tier: "sure_yes" });
    expect(m).toEqual({ s: { a: { mark: "yes", tier: "sure_yes" } } });
    expect(withMark(m, "s", "a", null)).toEqual({ s: {} });
  });

  it("show at once, take the server's tier, and go back when the save fails", async () => {
    const answer = { search_id: "s", place_id: "a", mark: "yes", haiku_tier: "unsure", tier: "likely_yes" } as const;
    vi.mocked(putMark).mockResolvedValueOnce(answer);
    const ok = markPlace("s", "a", "yes");
    expect(getApp2().marks).toEqual({ s: { a: { mark: "yes", tier: "sure_yes" } } }); // the guess
    await ok;
    expect(getApp2().marks).toEqual({ s: { a: { mark: "yes", tier: "likely_yes" } } });
    expect(putMark).toHaveBeenCalledWith("s", "a", "yes");

    vi.mocked(putMark).mockRejectedValueOnce(new Error("500"));
    await markPlace("s", "a", "no");
    expect(getApp2().marks).toEqual({ s: { a: { mark: "yes", tier: "likely_yes" } } });
    expect(getApp2().markError).toMatch(/Couldn't save/);
  });

  it("are sent with PUT, the mark in the body and the client header", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue(json({ search_id: "s", place_id: "a", mark: null, haiku_tier: "unsure", tier: "unsure" }));
    await apiClient("http://x/api/v1", fetch).markPlace("s", "a", "clear");
    const req = fetch.mock.calls[0]![0] as Request;
    expect(req.method).toBe("PUT");
    expect(new URL(req.url).pathname).toBe("/api/v1/searches/s/places/a/mark");
    expect(req.headers.get("X-Earthgrep-Client")).toBe("web/1");
    expect(await req.json()).toEqual({ mark: "clear" });
  });
});
