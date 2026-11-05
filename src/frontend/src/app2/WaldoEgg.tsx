// The "find Waldo" easter egg's part of the chat (waldo.ts has the rest): under the agent's "Found him!", where he
// turned up once the map has landed, and a button to spin the globe and find him again.
import { useEffect, useRef } from "react";
import type { JobEvent, TurnView } from "./turn";
import { findAgain, SPOTS, useWaldo, WALDO, WORDS } from "./waldo";

/** A final event that came in just now (not an old chat being opened) starts the egg by itself. */
const FRESH_MS = 60_000;

export default function WaldoEgg({ view, events }: { view: TurnView; events: JobEvent[] }) {
  const egg = view.final?.easter_egg === WALDO;
  const at = events.find((e) => e.type === "final")?.at;
  const s = useWaldo();
  const started = useRef(false);
  useEffect(() => {
    if (!egg || started.current || !at) return;
    started.current = true;
    if (Date.now() - Date.parse(at) < FRESH_MS) findAgain();
  }, [egg, at]);
  if (!egg) return null;
  return (
    <div className="waldo-row">
      {s.arrived && s.spot !== null && <p className="waldo-found">{WORDS.foundAt(SPOTS[s.spot]!.name)}</p>}
      <button type="button" className="waldo-btn" onClick={findAgain}>
        {WORDS.again}
      </button>
    </div>
  );
}
