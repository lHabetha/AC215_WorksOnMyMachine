import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ApiError, NetworkError } from "../api/client";
import report from "../mocks/fixtures/v2/report.json";
import FileCards from "./FileCards";
import FinalMessage from "./FinalMessage";
import { getFile } from "./getFile";
import { foldTurn, type JobEvent } from "./turn";

const view = foldTurn(report.events as JobEvent[]);

describe("file cards", () => {
  it("fold the turn's file events in order, once each", () => {
    expect(view.files.map((f) => f.format)).toEqual(["pdf", "csv"]);
    const again = foldTurn([...(report.events as JobEvent[]), { ...(report.events[7] as JobEvent), seq: 99 }]);
    expect(again.files).toHaveLength(2);
  });

  it("show under the answer: kind, name, places, size, Download", () => {
    const h = renderToStaticMarkup(<FinalMessage view={view} fallback={null} showCost={false} />);
    expect(h).toContain("PDF report");
    expect(h).toContain("earthgrep-golf-courses-round-1.pdf");
    expect(h).toMatch(/83 places · 28 kB/);
    expect(h).toContain(">Download<");
    expect(h.indexOf("are under this answer")).toBeLessThan(h.indexOf("file-cards"));
    expect(renderToStaticMarkup(<FileCards files={[]} />)).toBe("");
  });

  it("download: saves the fetched file under its name, or says what went wrong", async () => {
    const f = view.files[0]!;
    const saved: [string, Blob][] = [];
    const blob = new Blob(["%PDF"]);
    const got = await getFile(
      f,
      async (url) => (url === f.url ? blob : new Blob()),
      (n, b) => saved.push([n, b]),
    );
    expect(got).toBeNull();
    expect(saved).toEqual([[f.name, blob]]);
    const gone = async () => Promise.reject(new ApiError(404, "not_found", "This file does not exist or was deleted."));
    expect(await getFile(f, gone)).toBe("This file does not exist or was deleted.");
    expect(await getFile(f, async () => Promise.reject(new NetworkError("offline")))).toMatch(/did not work/);
  });
});
