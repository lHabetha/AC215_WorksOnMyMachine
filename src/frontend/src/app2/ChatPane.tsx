// The chat (middle left): messages, each agent turn with its process panel, and the composer. P41 placeholder; P43-P46
// fill it.
import { Wordmark } from "../components/Bits";

export default function ChatPane() {
  return (
    <div className="chat-body">
      <header className="chat-head">
        <Wordmark />
      </header>
      <div className="chat-scroll">
        <p className="placeholder">Ask for a kind of place, e.g. “golf courses in Massachusetts”.</p>
      </div>
      <form className="composer" onSubmit={(e) => e.preventDefault()}>
        <textarea rows={2} placeholder="Find…" aria-label="Message" />
      </form>
    </div>
  );
}
