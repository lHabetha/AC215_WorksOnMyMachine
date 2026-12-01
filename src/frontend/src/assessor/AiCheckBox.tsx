// "Check with AI": a live look by Claude at the property's two photos, on request (POST .../ai-check). Offered on
// every property; most useful where nothing has checked yet. The answer is shown as a quick AI look, apart from the
// release's own result, and stays with the property while the server keeps it (asking again is free).
import { useState } from "react";
import { ApiError, SessionExpired } from "../api/client";
import { aiCheck, type AiCheck } from "./api";

const VERDICT: Record<AiCheck["verdict"], string> = {
  change: "Change seen",
  none: "No visible change",
  unclear: "Unclear",
};

type State = { phase: "idle" | "running" } | { phase: "done"; result: AiCheck } | { phase: "failed"; text: string };

export function AiResult({ result }: { result: AiCheck }) {
  return (
    <div className="ai-result" data-verdict={result.verdict}>
      <p className="ai-verdict">
        <span className="mark" aria-hidden="true" />
        {VERDICT[result.verdict]}
      </p>
      <p className="ai-summary">{result.summary}</p>
      {result.changes.length > 0 && (
        <ul className="ai-changes">
          {result.changes.map((c, i) => (
            <li key={`${c.kind}-${i}`}>
              <span className="ai-kind">{c.label}</span>
              {c.what && <span className="ai-what">{c.what}</span>}
              {!c.sure && <span className="ai-unsure">not sure</span>}
            </li>
          ))}
        </ul>
      )}
      <p className="ai-note">Quick AI look at both photos, not checked by a person.</p>
    </div>
  );
}

export default function AiCheckBox({
  id,
  initial,
  prominent,
}: {
  id: string;
  initial: AiCheck | null;
  prominent: boolean;
}) {
  const [state, setState] = useState<State>(initial ? { phase: "done", result: initial } : { phase: "idle" });
  const run = () => {
    setState({ phase: "running" });
    aiCheck(id)
      .then((result) => setState({ phase: "done", result }))
      .catch((e: unknown) =>
        setState({
          phase: "failed",
          text:
            e instanceof SessionExpired
              ? "Your session has ended. Sign in again."
              : e instanceof ApiError
                ? e.message
                : "The AI check did not answer. Try again.",
        }),
      );
  };
  return (
    <section className="ai-check" data-prominent={prominent || undefined} aria-labelledby="ai-title" aria-live="polite">
      <h2 id="ai-title">AI check</h2>
      {state.phase === "done" ? (
        <AiResult result={state.result} />
      ) : state.phase === "running" ? (
        <p className="ai-running" role="status">
          <span className="ai-spin" aria-hidden="true" />
          The AI is comparing the 2023 and 2025 photos. This takes about half a minute.
        </p>
      ) : (
        <>
          <p className="ai-intro">
            {prominent
              ? "Nothing has checked this property yet. Let the AI compare its two photos now."
              : "Let the AI take a fresh look at the two photos."}
          </p>
          {state.phase === "failed" && <p className="ai-failed">{state.text}</p>}
          <button type="button" className="btn ai-go" onClick={run}>
            {state.phase === "failed" ? "Try again" : "Check with AI"}
          </button>
        </>
      )}
    </section>
  );
}
