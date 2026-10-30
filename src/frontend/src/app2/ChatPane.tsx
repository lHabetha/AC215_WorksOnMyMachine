// The chat (middle left), like ChatGPT: the user's messages, each agent turn (process panel, final message, footer),
// and the composer, whose Send turns into Stop while the agent works.
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Wordmark } from "../components/Bits";
import { CHAT_WORDS } from "../lib/words";
import AgentTurn from "./AgentTurn";
import StatusWord from "./StatusWord";
import { exportRound } from "./exportRound";
import { withChatScopes } from "./results";
import { setApp2 } from "./store";
import { runningToolOf, type JobEvent } from "./turn";
import { shownKeyFor, shownView, type Pick, type Turn } from "./useChat";

interface Props {
  turns: Turn[];
  loading: boolean;
  missing: boolean;
  busy: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  onPickSearch?: (searchId: string | null) => void;
  about?: Pick | null; // the clicked search the next message is about
}

export default function ChatPane({ turns, loading, missing, busy, onSend, onStop, onPickSearch, about }: Props) {
  // The map and the results show the latest turn with a round, or the one whose "Show" the user clicked. A message
  // just sent clears them until its own turn has a round (earlier rounds stay one click away: "Show on the map").
  const [picked, setPicked] = useState<string | null>(null);
  const [count, setCount] = useState(turns.length);
  const [cleared, setCleared] = useState<string | null>(null); // the sent turn the panes wait for
  if (count !== turns.length) {
    setCount(turns.length);
    setPicked(null); // a new message: back to the latest
    const added = turns.at(-1);
    setCleared(added?.sending ? added.key : null);
  }
  const shownKey = shownKeyFor(turns, picked, cleared);
  // A refine turn sends no scope event: the chat's earlier turns supply its scope outline.
  useEffect(() => {
    const v = shownView(turns, shownKey);
    setApp2({
      view:
        v &&
        withChatScopes(
          v,
          turns.flatMap((t) => t.events),
        ),
    });
  }, [turns, shownKey]);

  const scroller = useRef<HTMLDivElement>(null);
  const pinned = useRef(true); // follow new output only while the user is at the bottom
  const last = turns.at(-1);
  const size = turns.length + (last?.events.length ?? 0);
  // The running tool of the latest turn, for the status word's phase.
  const runningTool = busy && last ? runningToolOf(last.events as JobEvent[]) : null;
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
              <AgentTurn
                turn={t}
                shown={t.key === shownKey}
                onExport={exportRound}
                onShow={(searchId) => {
                  setPicked(t.key);
                  onPickSearch?.(searchId);
                }}
              />
            </div>
          ))
        )}
      </div>
      <p className="sr-only" aria-live="polite">
        {announce(last)}
      </p>
      <Composer
        busy={busy}
        disabled={missing}
        onSend={onSend}
        onStop={onStop}
        about={about ?? null}
        onClearAbout={() => onPickSearch?.(null)}
        status={busy ? <StatusWord tool={runningTool} /> : null}
      />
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
  about,
  onClearAbout,
  status,
}: {
  busy: boolean;
  disabled: boolean;
  onSend: (t: string) => void;
  onStop: () => void;
  about: Pick | null;
  onClearAbout: () => void;
  status: ReactNode; // the status word while a turn runs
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
      {(status || about) && (
        <div className="composer-top">
          {status}
          {about && (
            <p className="about-chip">
              <span>{CHAT_WORDS.about(about.handle, about.title)}</span>
              <button
                type="button"
                aria-label={CHAT_WORDS.aboutClear}
                title={CHAT_WORDS.aboutClear}
                onClick={onClearAbout}
              >
                ×
              </button>
            </p>
          )}
        </div>
      )}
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
