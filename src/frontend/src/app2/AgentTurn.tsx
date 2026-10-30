// One agent turn: the live process panel, then the final message and its footer.
import { useMemo } from "react";
import { CHAT_WORDS } from "../lib/words";
import { useFeatures } from "./features";
import FinalMessage, { type ExportFormat } from "./FinalMessage";
import ProcessPanel from "./ProcessPanel";
import { foldTurn, type JobEvent, type TurnView } from "./turn";
import type { Turn } from "./useChat";

export default function AgentTurn({
  turn,
  onExport,
}: {
  turn: Turn;
  onExport?: (view: TurnView, format: ExportFormat) => void;
}) {
  const view = useMemo(() => foldTurn(turn.events as JobEvent[]), [turn.events]);
  const features = useFeatures();
  if (turn.error) return <p className="agent-error">{turn.error}</p>;
  if (turn.sending) return <p className="agent-status">{CHAT_WORDS.sending}</p>;
  // A job gone from the event store (after 24 h without history): the server's message still has the answer.
  const fallback = turn.end === "expired" ? (turn.agent?.text ?? null) : null;
  const ended = !view.final && !fallback && turn.end && turn.end !== "done";
  return (
    <div className="agent">
      <ProcessPanel view={view} />
      {view.running && !turn.end && !view.items.length && <p className="agent-status">{CHAT_WORDS.working}</p>}
      <FinalMessage view={view} fallback={fallback} showCost={features.show_cost} onExport={onExport} />
      {ended && <p className="agent-error">{CHAT_WORDS.ended(turn.end!)}</p>}
    </div>
  );
}
