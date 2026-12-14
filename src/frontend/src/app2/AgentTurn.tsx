// One agent turn: the live process panel, then the final message, its footer and what the search found (FindsCard). It
// never waits silently: a turn with no news for 2 min offers Retry, an error from the agent is shown in the turn, and a
// turn ended here (Stop, Retry, a lost connection) stops looking busy at once.
import { useEffect, useMemo, useState } from "react";
import { CHAT_WORDS, FINAL_WORDS } from "../lib/words";
import { useCostShown } from "./features";
import FinalMessage, { type ExportFormat } from "./FinalMessage";
import FindsCard from "./FindsCard";
import ProcessPanel from "./ProcessPanel";
import { foldTurn, type JobEvent, type TurnView } from "./turn";
import { isHistory, isRunning, isStalled, type Turn } from "./useChat";
import WaldoEgg from "./WaldoEgg";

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
  onReload,
  onOpenFinds,
}: {
  turn: Turn;
  shown?: boolean; // its results are on the map
  onShow?: (searchId: string | null) => void;
  onExport?: (view: TurnView, format: ExportFormat) => void;
  onRetry?: () => void; // send the same message again
  onReload?: () => void; // "Show results again": an old answer's results from the saved chat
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
      <WaldoEgg view={view} events={turn.events as JobEvent[]} />
      {onReload && <Reload turn={turn} view={view} onReload={onReload} />}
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

/** An answer older than 24 h comes back as text only: one click loads its results again (map, list, images). */
export function Reload({ turn, view, onReload }: { turn: Turn; view: TurnView; onReload: () => void }) {
  if (turn.replay === "empty") return <p className="agent-note">{FINAL_WORDS.reloadEmpty}</p>;
  const old = isHistory(turn) && !!view.final?.search_id && Object.keys(view.rounds).length === 0;
  if (!old) return null;
  if (turn.replay === "loading")
    return (
      <p className="agent-status" role="status">
        {FINAL_WORDS.reloading}
      </p>
    );
  return (
    <p className="reload-row">
      {turn.replay === "failed" && <span className="agent-error">{FINAL_WORDS.reloadFailed} </span>}
      <button type="button" className="reload-results" onClick={onReload}>
        {FINAL_WORDS.reload}
      </button>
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
