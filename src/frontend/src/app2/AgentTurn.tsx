// One agent turn: the live process panel, the final message and its footer (P46).
import { useMemo } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CHAT_WORDS } from "../lib/words";
import ProcessPanel from "./ProcessPanel";
import { foldTurn, type JobEvent } from "./turn";
import type { Turn } from "./useChat";

export default function AgentTurn({ turn }: { turn: Turn }) {
  const view = useMemo(() => foldTurn(turn.events as JobEvent[]), [turn.events]);
  if (turn.error) return <p className="agent-error">{turn.error}</p>;
  if (turn.sending) return <p className="agent-status">{CHAT_WORDS.sending}</p>;
  // A job gone from the event store (after 24 h without history): the server's message still has the answer.
  const text = view.final?.text ?? (turn.end === "expired" ? turn.agent?.text : null);
  return (
    <div className="agent">
      <ProcessPanel view={view} />
      {view.running && !turn.end && !view.items.length && <p className="agent-status">{CHAT_WORDS.working}</p>}
      {text && <FinalText text={text} />}
      {!text && turn.end && turn.end !== "done" && <p className="agent-error">{CHAT_WORDS.ended(turn.end)}</p>}
    </div>
  );
}

export function FinalText({ text }: { text: string }) {
  return (
    <div className="final prose-chat">
      {/* No raw HTML: agent text is never trusted markup. */}
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
}
