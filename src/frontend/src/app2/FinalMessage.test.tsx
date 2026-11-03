import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import cantAnswer from "../mocks/fixtures/v2/cant-answer.json";
import golf from "../mocks/fixtures/v2/golf-ma.json";
import question from "../mocks/fixtures/v2/question.json";
import refined from "../mocks/fixtures/v2/refined.json";
import FinalMessage from "./FinalMessage";
import { changedLine, foldTurn, type JobEvent } from "./turn";

const html = (job: { events: unknown[] }, showCost = true, onExport?: () => void) =>
  renderToStaticMarkup(
    <FinalMessage view={foldTurn(job.events as JobEvent[])} fallback={null} showCost={showCost} onExport={onExport} />,
  );

describe("FinalMessage", () => {
  it("results: scope line, new search and export; the cost only once", () => {
    const h = html(golf, true, () => undefined);
    expect(h).toContain("New search");
    expect(h).toContain("Massachusetts · 2025 · 40 m");
    expect(h).toContain(">CSV<");
    expect(h).not.toContain("$0.14"); // the process line above gives it
    const reply = { events: [{ seq: 1, type: "final", at: "", data: { kind: "reply", text: "hi", cost_usd: 0.14 } }] };
    expect(html(reply)).toContain("$0.14"); // no steps, no process line: the footer gives it
    expect(html(reply, false)).not.toContain("$0.14");
    expect(html(golf, false)).not.toContain("CSV");
  });

  it("the scope line: in the footer, unless the agent's text has it", () => {
    expect(html(golf)).toContain('scope-line">Massachusetts · 2025 · 40 m'); // its text says "(2025, 40 m)"
    const said = {
      events: [
        {
          seq: 1,
          type: "final",
          at: "",
          data: { kind: "results", text: "Done.\n\n**Arizona · 2025 · 40 m**", scope_line: "Arizona · 2025 · 40 m" },
        },
      ],
    };
    expect(html(said)).not.toContain("scope-line");
  });

  it("refined round: says what changed, once", () => {
    expect(html(refined)).toMatch(/final-changed">Changed since round 1/);
    expect(html(golf)).not.toContain("final-changed"); // the agent's text already says it
  });

  it("changedLine: dropped when the text contains it, whatever the case, markup or full stop", () => {
    const changed = "Changed since round 1: LR on 64 labels";
    expect(changedLine("Done. **Changed since round 1: LR on 64 labels.**", changed)).toBeNull();
    expect(changedLine("I refined it: changed since round 1:  lr on 64 labels", changed)).toBeNull();
    expect(changedLine("I refined the search.", changed)).toBe(changed);
    expect(changedLine("anything", null)).toBeNull();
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
