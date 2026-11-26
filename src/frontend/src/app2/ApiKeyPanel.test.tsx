import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ApiKeyPanel } from "./ApiKeyPanel";

describe("API key panel", () => {
  it("opens loading, with the close button and the dialog label", () => {
    const h = renderToStaticMarkup(<ApiKeyPanel onClose={() => undefined} />);
    expect(h).toContain('aria-label="API key"');
    expect(h).toContain("Loading…");
    expect(h).toContain(">Close<");
  });
});
