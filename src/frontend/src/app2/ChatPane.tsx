// The chat (middle left), like ChatGPT: the user's messages, each agent turn (process panel, final message, footer),
// and the composer, whose Send turns into Stop while the agent works.
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Wordmark } from "../components/Bits";
import { CHAT_WORDS } from "../lib/words";
import AgentTurn from "./AgentTurn";
import type { Turn } from "./useChat";

interface Props {
  turns: Turn[];
  loading: boolean;
  missing: boolean;
  busy: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}

export default function ChatPane({ turns, loading, missing, busy, onSend, onStop }: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true); // follow new output only while the user is at the bottom
  const last = turns.at(-1);
  const size = turns.length + (last?.events.length ?? 0);
  useEffect(() => {
    const el = scroller.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [size]);

  return (
    <div className="chat-body">
      <header className="chat-head">
        <Wordmark />
      </header>
      <div
        ref={scroller}
        className="chat-scroll"
        onScroll={(e) => {
          const el = e.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48;
        }}
      >
        {missing ? (
          <p className="placeholder">{CHAT_WORDS.missing}</p>
        ) : loading ? (
          <p className="placeholder">{CHAT_WORDS.loading}</p>
        ) : turns.length === 0 ? (
          <p className="placeholder">{CHAT_WORDS.empty}</p>
        ) : (
          turns.map((t) => (
            <div key={t.key} className="turn">
              <p className="user-msg">{t.text}</p>
              <AgentTurn turn={t} />
            </div>
          ))
        )}
      </div>
      <p className="sr-only" aria-live="polite">
        {announce(last)}
      </p>
      <Composer busy={busy} disabled={missing} onSend={onSend} onStop={onStop} />
    </div>
  );
}

/** What a screen reader hears about the latest turn: that it started, and how it ended (not every streamed word). */
function announce(t: Turn | undefined) {
  if (!t) return "";
  if (t.error) return t.error;
  const final = t.events.find((e) => e.type === "final")?.data as { text?: string } | undefined;
  if (final?.text) return final.text;
  return t.end && t.end !== "done" ? CHAT_WORDS.ended(t.end) : CHAT_WORDS.working;
}

function Composer({
  busy,
  disabled,
  onSend,
  onStop,
}: {
  busy: boolean;
  disabled: boolean;
  onSend: (t: string) => void;
  onStop: () => void;
}) {
  const [text, setText] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const ok = !busy && !disabled && text.trim().length > 0 && text.length <= 500;
  const submit = () => {
    if (!ok) return;
    onSend(text.trim());
    setText("");
  };
  // Grow with the text, up to about eight lines.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`;
  }, [text]);
  const key = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };
  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <div className="composer-box">
        <textarea
          ref={box}
          rows={1}
          value={text}
          maxLength={500}
          placeholder={CHAT_WORDS.placeholder}
          aria-label={CHAT_WORDS.message}
          disabled={disabled}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={key}
        />
        {busy ? (
          <button type="button" className="send stop" onClick={onStop}>
            {CHAT_WORDS.stop}
          </button>
        ) : (
          <button type="submit" className="send" disabled={!ok}>
            {CHAT_WORDS.send}
          </button>
        )}
      </div>
    </form>
  );
}
