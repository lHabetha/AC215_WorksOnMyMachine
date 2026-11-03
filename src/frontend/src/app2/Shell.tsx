// /app2's frame: chats | chat | map | results. Chats and Results fold to a thin rail with a button to open them again;
// every border drags (and takes arrow keys; a double click resets it). On phones the panes become bottom tabs: Chat,
// Map, Results, with the chats list behind a button. One DOM for both, so the map is never rebuilt. The results stay folded
// (hover the rail to peek) until pinned: by the rail's button, or when asked (`reveal`: "See all", a picture under the
// answer).
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { useLocation } from "react-router";
import { PANE_WORDS } from "../lib/words";
import {
  fit,
  fitClosed,
  loadLayout,
  PANES,
  PHONE_BELOW,
  resize,
  saveLayout,
  toggle,
  type Layout,
  type PaneId,
} from "./layout";
import { IconChats, IconFold, IconResults } from "./icons";
import { setApp2, useApp2 } from "./store";
import { usePeek } from "./usePeek";

export type PhoneTab = "chats" | "chat" | "map" | "results";

export interface ShellProps {
  chats: ReactNode; // the chats sidebar's body
  chatsRail?: ReactNode; // more buttons on the folded chats rail (new chat, account)
  chat: ReactNode;
  map: ReactNode;
  results: ReactNode;
  resultsCount?: number; // shown on the folded results rail and the phone tab
  tab?: PhoneTab; // phone: the tab to show (e.g. Map after a place is picked)
  onTab?: (tab: PhoneTab) => void;
  reveal?: number; // bumped: open the results (on phones the page shows the Results tab)
}

function useViewport() {
  const [w, setW] = useState(() => window.innerWidth);
  useEffect(() => {
    const on = () => setW(window.innerWidth);
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return w;
}

export default function Shell(props: ShellProps) {
  const viewport = useViewport();
  const [saved, setSaved] = useState<Layout>(() => loadLayout(window.innerWidth));
  const [ownTab, setOwnTab] = useState<PhoneTab>("chat");
  // Phone: picking a chat (or New chat) in the chats tab goes on to that chat.
  const { pathname } = useLocation();
  const [seenPath, setSeenPath] = useState(pathname);
  if (pathname !== seenPath) {
    setSeenPath(pathname);
    if (ownTab === "chats") setOwnTab("chat");
  }
  const tab = props.tab ?? ownTab;
  const setTab = (t: PhoneTab) => (props.onTab ?? setOwnTab)(t);
  useEffect(() => saveLayout(saved), [saved]);

  const phone = viewport < PHONE_BELOW;
  // Phone: a tab switch hides the pane that had focus; focus the pane now shown, so the keyboard and screen readers
  // stay where the eye is (unless focus is already inside it, as in its own tab button).
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!phone) return;
    const pane = root.current?.querySelector<HTMLElement>(`.pane[data-pane="${tab}"]`);
    const active = document.activeElement;
    if (pane && active && active !== document.body && !pane.contains(active) && !active.closest(".tabs"))
      pane.focus({ preventScroll: true });
  }, [phone, tab]);
  // "See all" or the chat's fold button closes the chat column on wide screens (it stays mounted, so a running turn
  // goes on).
  const closedAsked = useApp2((s) => !!s.chatClosed);
  const chatClosed = closedAsked && !phone;
  useEffect(() => {
    if (closedAsked && phone) setApp2({ chatClosed: false });
  }, [closedAsked, phone]);
  const l = chatClosed ? fitClosed(saved, viewport) : fit(saved, viewport);
  const width = (id: PaneId) => (phone ? undefined : l[id]);
  // The folded results peek as an overlay on hover; the rail keeps its place, so the map does not move.
  const peek = usePeek(!phone && !l.resultsOpen);
  // A drag works on what is drawn, so a pane squeezed by a small window grows from where it is.
  const drag = (id: PaneId, w: number) =>
    setSaved((s) => ({
      ...resize(l, id, w, viewport),
      chat: chatClosed ? s.chat : resize(l, id, w, viewport).chat,
      chatsOpen: s.chatsOpen,
      resultsOpen: s.resultsOpen,
    }));
  const fold = (id: "chats" | "results", open?: boolean) =>
    setSaved((s) => {
      if (chatClosed) return toggle(s, id, open);
      const next = toggle(fit(s, viewport), id, open);
      // Chats opened in a window too narrow for them and the results: the results fold to make room.
      return id === "chats" && next.chatsOpen && !fit(next, viewport).chatsOpen ? toggle(next, "results", false) : next;
    });
  // Asked to bring the results into view: pin them on wide screens (phones: the page picks the tab).
  const reveal = props.reveal ?? 0;
  const [seen, setSeen] = useState(reveal);
  if (reveal !== seen) {
    setSeen(reveal);
    if (!phone && !l.resultsOpen) setSaved((s) => toggle(chatClosed ? s : fit(s, viewport), "results", true));
  }

  return (
    <div ref={root} className={`eg2 ${phone ? "phone" : "desk"}`} data-tab={tab}>
      <div className="panes">
        {l.chatsOpen || phone ? (
          <aside
            className="pane chats"
            style={{ width: width("chats") }}
            aria-label={PANE_WORDS.chats}
            data-pane="chats"
            tabIndex={-1}
          >
            <header className="pane-head">
              <h2>{PANE_WORDS.chats}</h2>
              {/* Closed chat: this sidebar holds the way back, so it stays open. */}
              {!chatClosed && (
                <button
                  type="button"
                  className="icon-btn"
                  title={PANE_WORDS.fold(PANE_WORDS.chats)}
                  aria-label={PANE_WORDS.fold(PANE_WORDS.chats)}
                  onClick={() => (phone ? setTab("chat") : fold("chats", false))}
                >
                  <IconFold side="left" />
                </button>
              )}
            </header>
            <div className="pane-body">{props.chats}</div>
          </aside>
        ) : (
          <nav className="rail rail-left" style={{ width: PANES.chats.rail }} aria-label={PANE_WORDS.chats}>
            <button
              type="button"
              className="icon-btn"
              title={PANE_WORDS.open(PANE_WORDS.chats)}
              aria-label={PANE_WORDS.open(PANE_WORDS.chats)}
              onClick={() => fold("chats", true)}
            >
              <IconChats />
            </button>
            {props.chatsRail}
          </nav>
        )}
        {l.chatsOpen && !phone && (
          <Splitter id="chats" width={l.chats} edge="right" onResize={drag} label={PANE_WORDS.chats} />
        )}

        <main
          className="pane chat"
          style={{ width: width("chat"), display: chatClosed ? "none" : undefined }}
          aria-label={PANE_WORDS.chat}
          data-pane="chat"
          tabIndex={-1}
        >
          {props.chat}
        </main>
        {!phone && !chatClosed && (
          <Splitter id="chat" width={l.chat} edge="right" onResize={drag} label={PANE_WORDS.chat} />
        )}

        <section className="pane map" aria-label={PANE_WORDS.map} data-pane="map" tabIndex={-1}>
          {props.map}
        </section>

        {l.resultsOpen || phone ? (
          <>
            {!phone && (
              <Splitter id="results" width={l.results} edge="left" onResize={drag} label={PANE_WORDS.results} />
            )}
            <aside
              className="pane results"
              style={{ width: width("results") }}
              aria-label={PANE_WORDS.results}
              data-pane="results"
              tabIndex={-1}
            >
              <header className="pane-head">
                <h2>{PANE_WORDS.results}</h2>
                {!phone && (
                  <button
                    type="button"
                    className="icon-btn"
                    title={PANE_WORDS.fold(PANE_WORDS.results)}
                    aria-label={PANE_WORDS.fold(PANE_WORDS.results)}
                    onClick={() => fold("results", false)}
                  >
                    <IconFold side="right" />
                  </button>
                )}
              </header>
              <div className="pane-body">{props.results}</div>
            </aside>
          </>
        ) : (
          <nav
            className="rail rail-right"
            style={{ width: PANES.results.rail }}
            aria-label={PANE_WORDS.results}
            {...peek.hover}
          >
            <button
              type="button"
              className="icon-btn"
              title={PANE_WORDS.open(PANE_WORDS.results)}
              aria-label={PANE_WORDS.open(PANE_WORDS.results)}
              onClick={() => {
                peek.stop();
                fold("results", true);
              }}
            >
              <IconResults />
            </button>
            {!!props.resultsCount && <span className="rail-count num">{props.resultsCount}</span>}
          </nav>
        )}
        {peek.open && (
          <aside
            className="pane results peek"
            style={{ width: l.results, right: PANES.results.rail }}
            aria-label={PANE_WORDS.results}
            {...peek.hover}
            onBlur={peek.blur}
          >
            <header className="pane-head">
              <h2>{PANE_WORDS.results}</h2>
            </header>
            <div className="pane-body">{props.results}</div>
          </aside>
        )}
      </div>

      {phone && (
        <nav className="tabs" aria-label="Panes">
          <button
            type="button"
            className="tab tab-icon"
            aria-label={PANE_WORDS.chats}
            aria-pressed={tab === "chats"}
            onClick={() => setTab("chats")}
          >
            <IconChats />
          </button>
          {(["chat", "map", "results"] as const).map((t) => (
            <button key={t} type="button" className="tab" aria-pressed={tab === t} onClick={() => setTab(t)}>
              {PANE_WORDS[t]}
              {t === "results" && !!props.resultsCount && <span className="tab-count num">{props.resultsCount}</span>}
            </button>
          ))}
        </nav>
      )}
    </div>
  );
}

const STEP = 16;

/** A pane's draggable border. edge="right": the pane is to its left and grows when dragged right. */
function Splitter({
  id,
  width,
  edge,
  label,
  onResize,
}: {
  id: PaneId;
  width: number;
  edge: "left" | "right";
  label: string;
  onResize: (id: PaneId, width: number) => void;
}) {
  const start = useRef<{ x: number; w: number } | null>(null);
  const sign = edge === "right" ? 1 : -1;
  const down = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    start.current = { x: e.clientX, w: width };
    document.body.classList.add("eg2-dragging");
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (start.current) onResize(id, start.current.w + sign * (e.clientX - start.current.x));
  };
  const up = () => {
    start.current = null;
    document.body.classList.remove("eg2-dragging");
  };
  const key = (e: KeyboardEvent<HTMLDivElement>) => {
    const d = e.key === "ArrowRight" ? STEP : e.key === "ArrowLeft" ? -STEP : 0;
    if (d) {
      e.preventDefault();
      onResize(id, width + sign * d);
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      onResize(id, e.key === "Home" ? PANES[id].min : PANES[id].max);
    }
  };
  return (
    <div
      className="splitter"
      role="separator"
      aria-orientation="vertical"
      aria-label={PANE_WORDS.resize(label)}
      aria-valuenow={width}
      aria-valuemin={PANES[id].min}
      aria-valuemax={PANES[id].max}
      tabIndex={0}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
      onKeyDown={key}
      onDoubleClick={() => onResize(id, PANES[id].def)}
    />
  );
}
