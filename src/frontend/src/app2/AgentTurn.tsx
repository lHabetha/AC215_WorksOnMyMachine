// One agent turn: the live process panel, then the final message, its footer and what the search found (FindsCard).
// While it runs, everything that moves is here, at the turn's end: the steps as they stream, then one live line (the
// status words and the time so far). It never waits silently: a turn with no news for 45 s offers Retry, an error from
// the agent is shown in the turn, and a turn ended here (Stop, Retry, a lost connection) stops looking busy at once.
import { useEffect, useMemo, useState } from "react";
import { CHAT_WORDS, duration } from "../lib/words";
import { useCostShown } from "./features";
import FinalMessage, { type ExportFormat } from "./FinalMessage";
import FindsCard from "./FindsCard";
import ProcessPanel from "./ProcessPanel";
import StatusWord from "./StatusWord";
import { elapsedS, foldTurn, type JobEvent, type TurnView } from "./turn";
import { isRunning, isStalled, type Turn } from "./useChat";

/** The current time, ticking every `ms` while `on`. */
function useNow(on: boolean, ms = 5000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [on, ms]);
  return now;
}

const RETRY_AFTER = new Set(["failed", "network", "timeout", "expired"]);

export default function AgentTurn({
  turn,
  shown = false,
  onShow,
  onExport,
  onRetry,
  onOpenFinds,
}: {
  turn: Turn;
  shown?: boolean; // its results are on the map
  onShow?: (searchId: string | null) => void;
  onExport?: (view: TurnView, format: ExportFormat) => void;
  onRetry?: () => void; // send the same message again
  onOpenFinds?: (view: TurnView, placeId: string | null) => void; // a found place's page, or all of them
}) {
  const folded = useMemo(() => foldTurn(turn.events as JobEvent[]), [turn.events]);
  const running = isRunning(turn);
  // Ended here (Stop, Retry, polling gave up) without the agent saying so: not running any more.
  const view: TurnView =
    folded.running && !running
      ? { ...folded, running: false, runningTool: null, phase: turn.end === "failed" ? "failed" : "cancelled" }
      : folded;
  const now = useNow(running);
  const showCost = useCostShown();
  if (turn.error)
    return (
      <p className="agent-error">
        {turn.error} <RetryButton onRetry={onRetry} retried={turn.retried} />
      </p>
    );
  if (turn.sending) return <p className="agent-status">{CHAT_WORDS.sending}</p>;
  // A job gone from the event store (after 24 h without history): the server's message still has the answer.
  const fallback = turn.end === "expired" ? (turn.agent?.text ?? null) : null;
  const ended = !view.final && !fallback && turn.end && turn.end !== "done";
  const stalled = isStalled(turn, now);
  return (
    <div className="agent">
      <ProcessPanel view={view} />
      {view.running && !stalled && <LiveLine view={view} />}
      {stalled && (
        <p className="agent-error" role="status">
          {CHAT_WORDS.stalled} <RetryButton onRetry={onRetry} retried={turn.retried} />
        </p>
      )}
      {view.error && !view.final && <p className="agent-error">{view.error.message}</p>}
      <FinalMessage
        view={view}
        fallback={fallback}
        showCost={showCost}
        onExport={onExport}
        onShow={shown || !onShow ? undefined : () => onShow(view.final?.search_id ?? null)}
      />
      {view.final && view.final.kind !== "cancelled" && onOpenFinds && (
        <FindsCard view={view} onOpen={(placeId) => onOpenFinds(view, placeId)} />
      )}
      {ended && !(view.error && turn.end === "failed") && (
        <p className="agent-error">
          {turn.retried ? CHAT_WORDS.retried : CHAT_WORDS.ended(turn.end!)}{" "}
          {RETRY_AFTER.has(turn.end!) && <RetryButton onRetry={onRetry} retried={turn.retried} />}
        </p>
      )}
    </div>
  );
}

/** The one line that moves while the agent works: a pulse, the status words and the time so far. */
function LiveLine({ view }: { view: TurnView }) {
  const now = useNow(true, 1000);
  return (
    <p className="agent-live">
      <span className="live-dot" aria-hidden="true" />
      <StatusWord />
      <span className="live-time num">{duration(elapsedS(view, now))}</span>
    </p>
  );
}

function RetryButton({ onRetry, retried }: { onRetry?: () => void; retried?: boolean }) {
  if (!onRetry || retried) return null;
  return (
    <button type="button" className="retry" onClick={onRetry}>
      {CHAT_WORDS.retry}
    </button>
  );
}
