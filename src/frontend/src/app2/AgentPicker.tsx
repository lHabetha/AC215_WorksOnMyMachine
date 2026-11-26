// The agent picker in the composer, like a model picker: which agent a new chat talks to. A chat keeps the agent of
// its first message (the API answers 409 agent_mismatch otherwise), so in a chat with messages it only shows the agent.
import { useEffect, useRef, useState } from "react";
import type { AgentName } from "../api/client";
import { AGENT_WORDS } from "../lib/words";

const AGENTS: AgentName[] = ["default", "massachusetts"];

export default function AgentPicker({
  agent,
  locked,
  onPick,
}: {
  agent: AgentName;
  locked: boolean;
  onPick: (a: AgentName) => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !root.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  return (
    <div className="agent-picker" ref={root}>
      <button
        type="button"
        className="agent-btn"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`${AGENT_WORDS.pick}: ${AGENT_WORDS.name[agent]}`}
        title={locked ? AGENT_WORDS.locked : AGENT_WORDS.about[agent]}
        disabled={locked}
        onClick={() => setOpen((o) => !o)}
      >
        {AGENT_WORDS.name[agent]}
        {!locked && <span aria-hidden="true">▾</span>}
      </button>
      {open && (
        <ul className="agent-menu" role="listbox" aria-label={AGENT_WORDS.pick}>
          {AGENTS.map((a) => (
            <li key={a} role="option" aria-selected={a === agent}>
              <button
                type="button"
                onClick={() => {
                  onPick(a);
                  setOpen(false);
                }}
              >
                <span className="agent-name">
                  {AGENT_WORDS.name[a]}
                  {a === agent && <span aria-hidden="true"> ✓</span>}
                </span>
                <span className="agent-about">{AGENT_WORDS.about[a]}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
