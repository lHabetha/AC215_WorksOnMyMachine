import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import cantAnswer from "../mocks/fixtures/v2/cant-answer.json";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import question from "../mocks/fixtures/v2/question.json";
import refined from "../mocks/fixtures/v2/refined.json";
import FinalMessage from "./FinalMessage";
import { foldTurn, type JobEvent } from "./turn";

const html = (job: { events: unknown[] }, showCost = true, onExport?: () => void) =>
  renderToStaticMarkup(
    <FinalMessage view={foldTurn(job.events as JobEvent[])} fallback={null} showCost={showCost} onExport={onExport} />,
  );

describe("FinalMessage", () => {
  it("results: scope line, new search, cost and export", () => {
    const h = html(golf, true, () => undefined);
    expect(h).toContain("New search");
    expect(h).toContain("Massachusetts · 2025 · 40 m");
    expect(h).toContain("$0.14");
    expect(h).toContain(">CSV<");
    expect(html(golf, false)).not.toContain("$0.14");
    expect(html(golf, false)).not.toContain("CSV");
  });

  it("refined round: says what changed", () => {
    expect(html(refined)).toMatch(/final-changed">Changed since round 1/);
  });

  it("can't answer and question are marked; markdown is rendered, raw HTML not", () => {
    expect(html(cantAnswer)).toContain("Outside the searchable area");
    const q = html(question);
    expect(q).toContain("Question");
    expect(q).toContain("<strong>Georgia, the US state</strong>");
    const evil = {
      events: [{ seq: 1, type: "final", at: "", data: { kind: "reply", text: "<img src=x onerror=1>hi" } }],
    };
    expect(html(evil)).not.toContain("<img");
  });
});
