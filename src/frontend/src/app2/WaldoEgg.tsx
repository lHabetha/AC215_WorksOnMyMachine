// The "find Waldo" easter egg's part of the chat (waldo.ts has the rest): under the agent's answer, buttons to hide
// the hiker again or get a hint, and how long the find took.
import { useEffect, useRef } from "react";
import type { JobEvent, TurnView } from "./turn";
import { hide, hint, SPOTS, useWaldo, WALDO, WORDS } from "./waldo";

/** A final event that came in just now (not an old chat being opened) starts the game by itself. */
const FRESH_MS = 60_000;

export default function WaldoEgg({ view, events }: { view: TurnView; events: JobEvent[] }) {
  const egg = view.final?.easter_egg === WALDO;
  const at = events.find((e) => e.type === "final")?.at;
  const s = useWaldo();
  const started = useRef(false);
  useEffect(() => {
    if (!egg || started.current || !at) return;
    started.current = true;
    if (Date.now() - Date.parse(at) < FRESH_MS) hide();
  }, [egg, at]);
  if (!egg) return null;
  const hidden = s.spot !== null && s.foundS === null;
  return (
    <div className="waldo-row">
      {s.foundS !== null && s.spot !== null && (
        <p className="waldo-found">{WORDS.foundChat(s.foundS, SPOTS[s.spot]!.name)}</p>
      )}
      <button type="button" className="waldo-btn" onClick={hide}>
        {s.spot === null ? WORDS.start : WORDS.again}
      </button>
      {hidden && s.hiddenAt !== null && (
        <button type="button" className="waldo-btn" onClick={hint}>
          {WORDS.hint}
        </button>
      )}
    </div>
  );
}
