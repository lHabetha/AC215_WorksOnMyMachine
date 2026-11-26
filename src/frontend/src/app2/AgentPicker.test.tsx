import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import AgentPicker from "./AgentPicker";

const html = (locked: boolean, agent: "default" | "massachusetts" = "massachusetts") =>
  renderToStaticMarkup(<AgentPicker agent={agent} locked={locked} onPick={() => undefined} />);

describe("AgentPicker", () => {
  it("a new chat: names the agent and opens a menu", () => {
    const h = html(false);
    expect(h).toContain("Massachusetts");
    expect(h).toContain('aria-haspopup="listbox"');
    expect(h).not.toContain("disabled");
  });
  it("a chat with messages: shows its agent, cannot switch", () => {
    const h = html(true, "default");
    expect(h).toContain("Earthgrep");
    expect(h).toContain("disabled");
    expect(h).toContain("Start a new chat to switch");
  });
});
