// The rotating status phrase while a turn runs ("Calling Dora the Explorer…"), as the turn's folded process line: a new one
// every 4.5 s from Linus's 80 phrases, typed in character by character (under 1 s), then "…" (unless the phrase ends in its own punctuation). With reduced motion it
// shows at once. Not announced (aria-live off): the chat's own live region says when a turn starts and ends.
import { useEffect, useState } from "react";
import { ending, STATUS_EVERY_MS, statusWords, typeStepMs } from "../lib/statusWords";

const reduced = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export default function StatusWord() {
  const [next] = useState(() => statusWords());
  const [phrase, setPhrase] = useState(next);
  const [typed, setTyped] = useState(0);
  const [instant] = useState(reduced); // reduced motion: no typing

  useEffect(() => {
    const t = setInterval(() => {
      setPhrase(next());
      setTyped(0);
    }, STATUS_EVERY_MS);
    return () => clearInterval(t);
  }, [next]);

  // Type the phrase in; reduced motion shows it whole.
  useEffect(() => {
    if (instant) return;
    const t = setInterval(
      () =>
        setTyped((n) => {
          if (n + 1 >= phrase.length) clearInterval(t);
          return Math.min(phrase.length, n + 1);
        }),
      typeStepMs(phrase),
    );
    return () => clearInterval(t);
  }, [phrase, instant]);

  const shown = instant ? phrase.length : typed;
  const done = shown >= phrase.length;
  return (
    <span className="status-word" aria-live="off">
      {phrase.slice(0, shown)}
      {done && ending(phrase)}
    </span>
  );
}
