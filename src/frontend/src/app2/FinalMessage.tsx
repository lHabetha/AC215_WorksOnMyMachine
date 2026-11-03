// The end of an agent turn (03-long-version "The app"): the final message as the agent wrote it, marked by its kind
// (results, a reply, a question, can't answer, an error, stopped), with the scope line, a note when a new search was
// opened and what changed in a refined round (unless the agent's text already says it); the files the agent wrote
// (download cards); then the footer: the scope line (unless the text has it), export of the round and the turn's cost
// (unless the process line above already gives it).
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { FINAL_WORDS, usd } from "../lib/words";
import FileCards from "./FileCards";
import { changedLine, type TurnView } from "./turn";

export type ExportFormat = "json" | "csv";

export default function FinalMessage({
  view,
  fallback,
  showCost,
  onExport,
  onShow,
}: {
  view: TurnView;
  fallback: string | null; // the server's text when the job's events have expired
  showCost: boolean;
  onExport?: (view: TurnView, format: ExportFormat) => void;
  onShow?: () => void; // an earlier turn: put its results on the map again
}) {
  const f = view.final;
  const text = f?.text ?? fallback;
  if (!text) return null;
  const kind = f?.kind ?? "reply";
  const hasRound = Object.keys(view.rounds).length > 0;
  // The folded process line ("Worked 28 s · 7 steps · $0.14") shows the cost whenever the turn has steps and a cost.
  const inProcessLine = view.items.length > 0 && !!view.cost;
  const cost = showCost && !inProcessLine ? (f?.cost_usd ?? view.cost?.message_usd ?? null) : null;
  const changed = changedLine(text, f?.changed);
  // The agent is told to repeat the scope line in its text; the footer then leaves it out.
  const scopeLine = changedLine(text, f?.scope_line);
  return (
    <div className={`final-wrap k-${kind}`}>
      {(f?.new_search || kind === "question" || kind === "cant_answer") && (
        <p className="final-tag">
          {kind === "cant_answer"
            ? FINAL_WORDS.cantAnswer(f?.reason_code ?? null)
            : kind === "question"
              ? FINAL_WORDS.question
              : FINAL_WORDS.newSearch}
        </p>
      )}
      <FinalText text={text} />
      {changed && <p className="final-changed">{changed}</p>}
      <FileCards files={view.files} />
      {(scopeLine || hasRound || cost !== null) && (
        <footer className="final-foot">
          {scopeLine && <span className="scope-line">{scopeLine}</span>}
          {hasRound && onShow && (
            <button type="button" className="show-again" onClick={onShow}>
              {FINAL_WORDS.showAgain}
            </button>
          )}
          {hasRound && onExport && kind !== "cancelled" && (
            <span className="exports">
              {FINAL_WORDS.export}
              <button type="button" onClick={() => onExport(view, "json")}>
                JSON
              </button>
              <button type="button" onClick={() => onExport(view, "csv")}>
                CSV
              </button>
            </span>
          )}
          {cost !== null && <span className="num cost">{usd(cost)}</span>}
        </footer>
      )}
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
