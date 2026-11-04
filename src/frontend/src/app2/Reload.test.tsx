import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import { Reload } from "./AgentTurn";
import { foldTurn, type JobEvent } from "./turn";
import { isHistory, type Turn } from "./useChat";

// GET /jobs/{id} after 24 h: the server's history of an answer (status detail "history", its area, its text).
const history = [
  { seq: 1, type: "status", at: "", data: { phase: "done", detail: "history" } },
  { seq: 2, type: "final", at: "", data: { kind: "results", text: "Found 54.", search_id: "s-uuid" } },
];
const turn = (events: unknown[], replay?: Turn["replay"]): Turn => ({
  key: "k",
  text: "golf",
  jobId: "j",
  events: events as Turn["events"],
  sending: false,
  end: "done",
  error: null,
  agent: null,
  lastAt: 0,
  replay,
});
const html = (t: Turn) =>
  renderToStaticMarkup(<Reload turn={t} view={foldTurn(t.events as JobEvent[])} onReload={() => undefined} />);

describe("Show results again", () => {
  it("is offered on an old answer that had a search, and only there", () => {
    expect(isHistory(turn(history))).toBe(true);
    expect(html(turn(history))).toContain(">Show results again<");
    expect(html(turn(golf.events))).toBe(""); // a live answer has its results
    const reply = [history[0], { ...history[1], data: { kind: "reply", text: "Hi." } }];
    expect(html(turn(reply))).toBe(""); // no search: nothing to load
  });

  it("says when it is loading, failed or found nothing saved", () => {
    expect(html(turn(history, "loading"))).toContain("Loading the results");
    expect(html(turn(history, "loading"))).not.toContain("<button");
    const failed = html(turn(history, "failed"));
    expect(failed).toContain("did not load");
    expect(failed).toContain(">Show results again<"); // try again
    expect(html(turn([], "empty"))).toContain("No results were saved");
  });
});
