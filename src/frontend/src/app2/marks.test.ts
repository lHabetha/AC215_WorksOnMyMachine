import { afterEach, describe, expect, it, vi } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import { chatDetail, seedState, setMark } from "../mocks/v2";
import { markPlace, marksOf, withMark } from "./marks";
import { getApp2, resetApp2 } from "./store";

const NOW = Date.parse("2026-10-30T12:00:00Z");
const CHAT = "0c9f6a52-6a1e-4c55-9d43-1d1b2b0b6f01";
const round = golf.events.find((e) => e.type === "round")!.data as {
  search_id: string;
  results: { place_id: string }[];
};
const SID = round.search_id;
const [P1, P2] = [round.results[0]!.place_id, round.results[1]!.place_id];

describe("marks", () => {
  afterEach(() => {
    resetApp2();
    vi.unstubAllGlobals();
  });

  it("are saved by the mock and read back from the chat's detail", () => {
    const st = seedState(NOW - 1000);
    expect(setMark(st, SID, P1, "yes", NOW)).toMatchObject({ mark: "yes" });
    expect(setMark(st, SID, P2, "no", NOW + 1)).toMatchObject({ mark: "no" });
    expect(marksOf(chatDetail(st, CHAT, NOW + 2)!)[SID]).toEqual({ [P1]: "yes", [P2]: "no" });
    setMark(st, SID, P1, "clear", NOW + 3);
    expect(marksOf(chatDetail(st, CHAT, NOW + 4)!)[SID]).toEqual({ [P2]: "no" });
  });

  it("are refused for a place the search never listed, or a mark that is not yes, no or clear", () => {
    const st = seedState(NOW);
    expect(setMark(st, SID, "not-a-place", "yes", NOW)).toBeNull();
    expect(setMark(st, SID, P1, "maybe", NOW)).toBe("invalid");
  });

  it("take the latest user label and ignore Haiku's", () => {
    const label = (place_id: string, label: string, source: string, at: string) =>
      ({ place_id, label, source, created_at: at }) as never;
    const d = {
      searches: [
        {
          search: { id: "s" },
          labels: [
            label("a", "sure_no", "user", "2026-10-30T10:00:00Z"),
            label("a", "sure_yes", "user", "2026-10-30T11:00:00Z"),
            label("b", "sure_yes", "haiku", "2026-10-30T11:00:00Z"),
          ],
        },
      ],
    } as never;
    expect(marksOf(d)).toEqual({ s: { a: "yes" } });
    expect(withMark({ s: { a: "yes" } }, "s", "a", null)).toEqual({ s: {} });
  });

  it("show at once and go back when the save fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 200 })));
    const ok = markPlace("s", "a", "yes");
    expect(getApp2().marks).toEqual({ s: { a: "yes" } }); // before the server answers
    await ok;
    expect(getApp2().marks).toEqual({ s: { a: "yes" } });
    const put = vi.mocked(fetch).mock.calls[0]!;
    expect(put[0]).toBe("/api/v1/searches/s/places/a/mark");
    expect(JSON.parse(String(put[1]!.body))).toEqual({ mark: "yes" });

    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 500 })));
    await markPlace("s", "a", "no");
    expect(getApp2().marks).toEqual({ s: { a: "yes" } });
    expect(getApp2().markError).toMatch(/Couldn't save/);
  });
});
