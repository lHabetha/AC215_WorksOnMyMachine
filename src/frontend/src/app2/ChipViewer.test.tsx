import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import ChipViewer from "./ChipViewer";

type Check = components["schemas"]["CheckResultData"];
const base: Check = {
  search_id: "00000000-0000-0000-0000-000000000001",
  place_id: "00000000-0000-0000-0000-000000000002",
  label: "likely_yes",
  score: 0.5,
  chip_id: "a",
  chip_url: "/api/v1/chips/a",
  capped: false,
};
const html = (c: Check) => renderToStaticMarkup(<ChipViewer checks={[c]} start={0} onClose={() => undefined} />);

describe("ChipViewer", () => {
  it("a change check shows the before and after photos with their dates", () => {
    const h = html({
      ...base,
      captured: "2024-07",
      before_chip_id: "b",
      before_chip_url: "/api/v1/chips/b",
      before_captured: "2018-04",
    });
    expect(h).toContain("viewer-pair");
    expect(h).toContain("Before · photo Apr 2018");
    expect(h).toContain("After · photo Jul 2024");
    expect(h.indexOf("/api/v1/chips/b")).toBeLessThan(h.indexOf("/api/v1/chips/a"));
  });

  it("one image: no pair", () => {
    const h = html({ ...base, captured: "2019-05" });
    expect(h).not.toContain("viewer-pair");
    expect(h).toContain("/api/v1/chips/a");
  });
});
