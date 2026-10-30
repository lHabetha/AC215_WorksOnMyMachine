// The rotating status word while a turn runs ("Calling Dora the Explorer…"), pinned just above the composer: one
// every ~3 s, about half from the running tool's phase. Not announced (aria-live off): the chat's own live region says
// when a turn starts and ends.
import { useEffect, useState } from "react";
import { phaseOfTool, STATUS_EVERY_MS, statusWords } from "../lib/statusWords";

export default function StatusWord({ tool }: { tool: string | null }) {
  const [next] = useState(() => statusWords());
  const phase = phaseOfTool(tool);
  const [word, setWord] = useState(() => next(phase));
  useEffect(() => {
    const t = setInterval(() => setWord(next(phase)), STATUS_EVERY_MS);
    return () => clearInterval(t);
  }, [next, phase]);
  return (
    <p className="status-word" aria-live="off">
      {word}
    </p>
  );
}
