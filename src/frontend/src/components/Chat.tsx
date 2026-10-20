// The chat panel (frontend-contract 3.2): the conversation, prompt chips while it is empty, and the composer. The
// composer's text is the draft, kept across a sign-in and reloads.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { Concept, Health, Region } from "../api/client";
import { useCountdown } from "../lib/format";
import { draft, type Conversation } from "../state/conversations";
import type { JobView } from "../state/events";
import TurnView from "./Turn";

const MAX = 500; // characters per message (contract 4.3)

interface Props {
  conv: Conversation;
  views: JobView[];
  regions: Region[];
  concepts: Concept[];
  health: Health | null;
  busy: boolean;
  shown: number; // index of the turn whose results are on the map
  onSend: (text: string) => void;
  onShow: (turn: number) => void;
  onSelect: (turn: number, siteId: string) => void;
  onResume: (cmid: string) => void;
}

export default function Chat({
  conv,
  views,
  regions,
  concepts,
  health,
  busy,
  shown,
  onSend,
  onShow,
  onSelect,
  onResume,
}: Props) {
  const [text, setText] = useState(draft.get);
  const input = useRef<HTMLTextAreaElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const stick = useRef(true); // follow what arrives while the user is at the bottom
  const followedTo = useRef(0); // where following last put the view

  useEffect(() => draft.set(text), [text]);
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [text]);

  // A new message brings the view to the bottom; from there it follows everything that grows (events, images)
  // until the user scrolls up.
  const toBottom = (el: HTMLElement) => {
    el.scrollTop = el.scrollHeight;
    followedTo.current = el.scrollTop;
  };
  useLayoutEffect(() => {
    stick.current = true;
    if (list.current) toBottom(list.current);
  }, [conv.turns.length]);
  useEffect(() => {
    const el = list.current;
    if (!el || !body.current) return;
    const follow = new ResizeObserver(() => stick.current && toBottom(el));
    follow.observe(body.current);
    return () => follow.disconnect();
  }, []);

  const last = conv.turns.at(-1);

  const limited = last?.send_error?.code === "rate_limited" ? last : null;
  const wait = useCountdown(
    limited?.refused_at && limited.send_error?.retry_after_s
      ? limited.refused_at + limited.send_error.retry_after_s * 1000
      : null,
  );
  const canSend = !busy && wait === 0 && text.trim().length > 0;

  const send = (t: string) => {
    if (busy || wait > 0 || !t.trim()) return;
    onSend(t.slice(0, MAX));
    setText("");
  };
  const fill = (t: string) => {
    setText(t);
    requestAnimationFrame(() => {
      input.current?.focus();
      input.current?.setSelectionRange(t.length, t.length);
    });
  };

  const prompts = concepts.flatMap((c) => c.example_prompts.slice(0, 1)).slice(0, 8);
  // Search is loading or down: from /health, or because the latest message was turned away for it.
  const lastError = last?.send_error?.code ?? (last && views.at(-1)?.error?.code);
  const down = (health && (health.status === "down" || health.search !== "up")) || lastError === "search_unavailable";

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {down && (
        <p className="border-b border-amber/30 bg-amber/10 px-4 py-2 text-xs text-amber" role="status">
          {health?.search === "down" || health?.status === "down"
            ? "Search is not available right now, try again in a few minutes."
            : "Search is starting up, try again in a few minutes."}
        </p>
      )}
      <div
        ref={list}
        onScroll={(e) => {
          // Only the user moves the view up; content growing under it is not a reason to stop following.
          const el = e.currentTarget;
          if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) stick.current = true;
          else if (el.scrollTop < followedTo.current - 4) stick.current = false;
        }}
        className="min-h-0 flex-1 overflow-y-auto"
      >
        <div ref={body} className="flex min-h-full flex-col gap-6 px-4 py-4">
          {conv.turns.length === 0 ? (
            <div className="m-auto max-w-sm text-center">
              <p className="text-sm text-ink-2">
                Describe a kind of place and where to look. The agent finds places that look like it and checks them.
              </p>
              {prompts.length > 0 && (
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  {prompts.map((p) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => send(p)}
                      className="rounded-full bg-panel px-3 py-1.5 text-xs text-ink ring-1 ring-line hover:ring-phosphor/50"
                    >
                      {p}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : (
            conv.turns.map((t, i) => (
              <TurnView
                key={t.client_msg_id}
                turn={t}
                view={views[i]!}
                regions={regions}
                shown={i === shown}
                onShow={() => onShow(i)}
                onSelect={(siteId) => onSelect(i, siteId)}
                onResume={() => onResume(t.client_msg_id)}
                onResend={() => send(t.text)}
                onFill={fill}
              />
            ))
          )}
        </div>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          send(text);
        }}
        className="shrink-0 border-t border-line p-3"
      >
        <div className="flex items-end gap-2 rounded-xl bg-panel px-3 py-2 ring-1 ring-line focus-within:ring-phosphor/50">
          <textarea
            ref={input}
            value={text}
            rows={1}
            maxLength={MAX}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                send(text);
              }
            }}
            aria-label="Message"
            placeholder="golf courses in Massachusetts"
            className="min-h-6 flex-1 resize-none bg-transparent py-0.5 text-sm text-ink placeholder:text-muted focus:outline-none"
          />
          <button
            type="submit"
            disabled={!canSend}
            className="rounded-lg bg-phosphor px-3 py-1 text-sm font-medium text-ground disabled:bg-raised disabled:text-muted"
          >
            Send
          </button>
        </div>
        <div className="mt-1 flex min-h-4 justify-between gap-2 text-[11px] text-muted">
          <span>
            {wait > 0
              ? `Too many searches: you can send again in ${wait} s.`
              : busy
                ? "The agent is working on your last message."
                : "Enter to send, Shift+Enter for a new line"}
          </span>
          {text.length >= MAX - 100 && (
            <span className={`font-mono ${text.length >= MAX ? "text-pin" : ""}`}>
              {text.length}/{MAX}
            </span>
          )}
        </div>
      </form>
    </div>
  );
}
