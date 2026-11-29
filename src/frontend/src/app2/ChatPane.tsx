// The chat (middle left), like ChatGPT: the user's messages, each agent turn (process panel, whose folded line shows
// the status words while it runs, final message, footer, what it found), and the composer, whose Send turns into Stop
// while the agent works; a "Dig deeper" button on a place can put a message in it. Its header's Close button closes
// the chat card on wide screens (Shell's "Re-open chat" brings it back).
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Wordmark } from "../components/Bits";
import { useExamplePrompts } from "../lib/catalog";
import { capitalise, CHAT_WORDS, PANE_WORDS } from "../lib/words";
import type { AgentName } from "../api/client";
import AgentPicker from "./AgentPicker";
import AgentTurn from "./AgentTurn";
import { exportRound } from "./exportRound";
import { withChatScopes } from "./results";
import ModeSwitch from "../components/ModeSwitch";
import { IconFold } from "./icons";
import { foldChat, revealResults, setApp2, useApp2 } from "./store";
import { shownKeyFor, shownView, type Pick, type Turn } from "./useChat";

interface Props {
  turns: Turn[];
  loading: boolean;
  missing: boolean;
  busy: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  onPickSearch?: (searchId: string | null) => void;
  onRetry?: (key: string) => void;
  onReload?: (key: string) => void; // "Show results again" on an old answer
  about?: Pick | null; // the clicked search the next message is about
  agent?: AgentName; // which agent this chat talks to (a new chat: the picker's choice)
  agentLocked?: boolean; // a chat with messages keeps its agent
  onPickAgent?: (a: AgentName) => void;
}

export default function ChatPane({
  turns,
  loading,
  missing,
  busy,
  onSend,
  onStop,
  onPickSearch,
  onRetry,
  onReload,
  about,
  agent = "default",
  agentLocked = false,
  onPickAgent,
}: Props) {
  const assessor = useApp2((st) => st.features?.assessor === true);
  // The map and the results show the latest turn with a round, or the one whose "Show" the user clicked. A message
  // just sent clears them until its own turn has a round, or ends without one (a file): then the earlier results come
  // back. Earlier rounds stay one click away: "Show on the map".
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
  // A place picked in an earlier turn's finds: selected once that turn is shown.
  const pendingPlace = useRef<string | null>(null);
  // A refine turn sends no scope event: the chat's earlier turns supply its scope outline.
  useEffect(() => {
    const v = shownView(turns, shownKey);
    const selected = pendingPlace.current;
    pendingPlace.current = null;
    setApp2({
      view:
        v &&
        withChatScopes(
          v,
          turns.flatMap((t) => t.events),
        ),
      ...(selected ? { selected } : {}),
    });
  }, [turns, shownKey]);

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
        {/* The way to assessor mode, on the first screen; only where this server has that mode. */}
        {assessor && <ModeSwitch mode="search" />}
        <button
          type="button"
          className="icon-btn chat-fold"
          title={PANE_WORDS.closeChat}
          aria-label={PANE_WORDS.closeChat}
          onClick={foldChat}
        >
          <IconFold side="left" />
        </button>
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
          <Start onSend={onSend} disabled={busy} />
        ) : (
          turns.map((t) => (
            <div key={t.key} className="turn">
              <p className="user-msg">{t.text}</p>
              <AgentTurn
                turn={t}
                shown={t.key === shownKey}
                onExport={exportRound}
                onRetry={onRetry && (() => onRetry(t.key))}
                onReload={
                  onReload &&
                  (() => {
                    setPicked(t.key); // its results go on the map and into the list as they come
                    onReload(t.key);
                  })
                }
                onShow={(searchId) => {
                  setPicked(t.key);
                  onPickSearch?.(searchId);
                }}
                onOpenFinds={(_, placeId) => {
                  if (t.key !== shownKey) {
                    pendingPlace.current = placeId;
                    setPicked(t.key);
                  }
                  // "See all" or a picture: the results come into view (phones: the Results tab), the chat stays.
                  revealResults(placeId && t.key === shownKey ? placeId : undefined);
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
        agent={agent}
        agentLocked={agentLocked || !onPickAgent}
        onPickAgent={onPickAgent ?? (() => {})}
      />
    </div>
  );
}

/** A new chat: what to ask, the backend's example searches (they send at a click), and what Earthgrep can see. */
function Start({ onSend, disabled }: { onSend: (text: string) => void; disabled: boolean }) {
  const prompts = useExamplePrompts().slice(0, 6);
  return (
    <section className="start">
      <p className="placeholder">{prompts.length ? CHAT_WORDS.emptyExamples : CHAT_WORDS.empty}</p>
      {prompts.length > 0 && (
        <div className="start-chips" aria-label={CHAT_WORDS.examples}>
          {prompts.map((p) => (
            <button key={p} type="button" disabled={disabled} onClick={() => onSend(p)}>
              {capitalise(p)}
            </button>
          ))}
        </div>
      )}
      <p className="start-about">{CHAT_WORDS.sees}</p>
    </section>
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
  agent,
  agentLocked,
  onPickAgent,
}: {
  busy: boolean;
  disabled: boolean;
  onSend: (t: string) => void;
  onStop: () => void;
  about: Pick | null;
  onClearAbout: () => void;
  agent: AgentName;
  agentLocked: boolean;
  onPickAgent: (a: AgentName) => void;
}) {
  const [text, setText] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  // A "Dig deeper" button's message: into the box, ready to finish and send.
  const draft = useApp2((s) => s.draft);
  const [draftSeen, setDraftSeen] = useState(draft?.n ?? 0);
  if (draft && draft.n !== draftSeen) {
    setDraftSeen(draft.n);
    setText(draft.text);
  }
  const startDraft = useRef(draftSeen);
  useEffect(() => {
    const el = box.current;
    if (!el || draftSeen === startDraft.current) return;
    el.focus({ preventScroll: true });
    el.setSelectionRange(el.value.length, el.value.length);
  }, [draftSeen]);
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
      {about && (
        <div className="composer-top">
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
        <AgentPicker agent={agent} locked={agentLocked} onPick={onPickAgent} />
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
