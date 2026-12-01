// The small switch between Earthgrep's two modes: Search (the chat and the map) and Changes (the change explorer:
// property changes on Cape Cod, a research tool). Shown in both; the mode on screen is marked. No mode is remembered: a link or a sign-in decides.
import { Link } from "react-router";
import "./modeSwitch.css";

export default function ModeSwitch({
  mode,
  searchPath = "/app2",
}: {
  mode: "search" | "assessor";
  searchPath?: string;
}) {
  return (
    <nav className="mode-switch" aria-label="Mode">
      <Link to={searchPath} aria-current={mode === "search" ? "page" : undefined}>
        Search
      </Link>
      <Link to="/assessor" aria-current={mode === "assessor" ? "page" : undefined}>
        Changes
      </Link>
    </nav>
  );
}
