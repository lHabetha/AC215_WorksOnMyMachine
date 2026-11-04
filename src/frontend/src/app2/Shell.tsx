// /app2's frame. Wide screens: the map fills the window and the chat and the results float over it as cards (Alvin
// picked this "float" layout over the four columns, 2 Nov). The chat card's header opens the chats list over the chat
// and starts a new chat; its Close button folds the card to a "Re-open chat" button. The results card comes when a
// search has places (or when asked: "See all", a picture under the answer) and folds to a "Results N" button. The map
// fits places clear of the cards (MapPadding). Phones: one pane at a time, with Chat, Map and Results as bottom tabs
// and the chats list behind a button. One DOM for each, so the map is never rebuilt.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router";
import type { PaddingOptions } from "maplibre-gl";
import { PANE_WORDS } from "../lib/words";
import { IconChats, IconFold, IconNew } from "./icons";
import { MapPadding } from "./mapPadding";
import { setApp2, useApp2 } from "./store";

export type PhoneTab = "chats" | "chat" | "map" | "results";
export const PHONE_BELOW = 768; // bottom tabs: Chat, Map, Results

export interface ShellProps {
  chats: ReactNode; // the chats list
  chat: ReactNode;
  map: ReactNode;
  results: ReactNode;
  resultsCount?: number; // on the folded results button and the phone tab
  tab?: PhoneTab; // phone: the tab to show (e.g. Map after a place is picked)
  onTab?: (tab: PhoneTab) => void;
  reveal?: number; // bumped: bring the results into view (on phones the page shows the Results tab)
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
  return viewport < PHONE_BELOW ? <Phone {...props} /> : <Float {...props} viewport={viewport} />;
}

// ---- wide screens: the map, the chat and results cards over it ----

const GAP = 12; // between a card and the window's edge
const clamp = (x: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, x));
/** The cards' widths for a window: the chat 340-420 px, the results 300-380 px, the map keeps the middle. */
const cardWidths = (viewport: number) => ({
  chat: Math.round(clamp(viewport * 0.3, 340, 420)),
  results: Math.round(clamp(viewport * 0.26, 300, 380)),
});

function Float(props: ShellProps & { viewport: number }) {
  const chatOpen = !useApp2((s) => s.chatClosed);
  const [drawer, setDrawer] = useState(false);
  const [resultsOpen, setResultsOpen] = useState(true);
  // Asked to bring the results into view: the card opens (the chat stays, there is room for both).
  const reveal = props.reveal ?? 0;
  const [seen, setSeen] = useState(reveal);
  if (reveal !== seen) {
    setSeen(reveal);
    setResultsOpen(true);
  }
  const n = props.resultsCount ?? 0;
  const resultsShown = resultsOpen && n > 0;
  const w = cardWidths(props.viewport);
  const clear = 2 * GAP + 24; // a card, its margin and some air
  const padding: PaddingOptions = {
    top: 56,
    bottom: 48,
    left: chatOpen ? w.chat + clear : 48,
    right: resultsShown ? w.results + clear : 48,
  };
  return (
    <div
      className="eg2 desk"
      data-chat={chatOpen ? "open" : "closed"}
      data-results={n === 0 ? "none" : resultsShown ? "open" : "folded"}
      style={{ ["--chat-w" as string]: `${w.chat}px`, ["--results-w" as string]: `${w.results}px` }}
    >
      <div className="panes">
        <section className="pane map" aria-label={PANE_WORDS.map} data-pane="map">
          <MapPadding.Provider value={padding}>{props.map}</MapPadding.Provider>
        </section>

        {!chatOpen && <Reopen />}
        {/* Hidden, not unmounted, while closed: the chat puts the shown turn on the map. */}
        <div className="card card-chat" style={{ display: chatOpen ? undefined : "none" }}>
          <div className="card-tools">
            <button
              type="button"
              className="icon-btn"
              title={PANE_WORDS.chats}
              aria-label={PANE_WORDS.chats}
              onClick={() => setDrawer(true)}
            >
              <IconChats />
            </button>
            <NewChat />
          </div>
          <main className="card-body" aria-label={PANE_WORDS.chat} data-pane="chat">
            {props.chat}
          </main>
          <ChatsDrawer open={drawer} onClose={() => setDrawer(false)}>
            {props.chats}
          </ChatsDrawer>
        </div>

        {n > 0 &&
          (resultsShown ? (
            <aside className="card card-results" aria-label={PANE_WORDS.results} data-pane="results">
              <header className="pane-head">
                <h2>
                  {PANE_WORDS.results} <span className="num">{n}</span>
                </h2>
                <button
                  type="button"
                  className="icon-btn"
                  title={PANE_WORDS.fold(PANE_WORDS.results)}
                  aria-label={PANE_WORDS.fold(PANE_WORDS.results)}
                  onClick={() => setResultsOpen(false)}
                >
                  <IconFold side="right" />
                </button>
              </header>
              <div className="pane-body">{props.results}</div>
            </aside>
          ) : (
            <button type="button" className="card-btn card-btn-right" onClick={() => setResultsOpen(true)}>
              {PANE_WORDS.results} <span className="num">{n}</span>
            </button>
          ))}
      </div>
    </div>
  );
}

/** The way back to a closed chat. Takes the keyboard's focus, since the Close button that had it has gone; gives it to
 * the composer. */
function Reopen() {
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => button.current?.focus(), []);
  return (
    <button
      ref={button}
      type="button"
      className="card-btn card-btn-left"
      onClick={() => {
        setApp2({ chatClosed: false });
        requestAnimationFrame(() => document.querySelector<HTMLElement>(".composer textarea")?.focus());
      }}
    >
      {PANE_WORDS.reopenChat}
    </button>
  );
}

function NewChat() {
  const navigate = useNavigate();
  return (
    <button
      type="button"
      className="icon-btn"
      title={PANE_WORDS.newChat}
      aria-label={PANE_WORDS.newChat}
      onClick={() => {
        setApp2({ view: null });
        navigate("/app2");
      }}
    >
      <IconNew />
    </button>
  );
}

/** The chats list over the chat card; a pick (the address changes), Esc or a click beside it closes it. */
function ChatsDrawer({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  const { pathname } = useLocation();
  const [seen, setSeen] = useState(pathname);
  if (pathname !== seen) {
    setSeen(pathname);
    if (open) onClose();
  }
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <>
      <div className="drawer-scrim" onClick={onClose} />
      <aside className="drawer" aria-label={PANE_WORDS.chats}>
        <header className="pane-head">
          <h2>{PANE_WORDS.chats}</h2>
          <button
            type="button"
            className="icon-btn"
            title={PANE_WORDS.fold(PANE_WORDS.chats)}
            aria-label={PANE_WORDS.fold(PANE_WORDS.chats)}
            onClick={onClose}
          >
            <IconFold side="left" />
          </button>
        </header>
        <div className="pane-body">{children}</div>
      </aside>
    </>
  );
}

// ---- phones: one pane at a time, bottom tabs ----

function Phone(props: ShellProps) {
  const [ownTab, setOwnTab] = useState<PhoneTab>("chat");
  // Picking a chat (or New chat) in the chats tab goes on to that chat.
  const { pathname } = useLocation();
  const [seenPath, setSeenPath] = useState(pathname);
  if (pathname !== seenPath) {
    setSeenPath(pathname);
    if (ownTab === "chats") setOwnTab("chat");
  }
  const tab = props.tab ?? ownTab;
  const setTab = (t: PhoneTab) => (props.onTab ?? setOwnTab)(t);
  // A tab switch hides the pane that had focus; focus the pane now shown, so the keyboard and screen readers stay where
  // the eye is (unless focus is already inside it, as in its own tab button).
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const pane = root.current?.querySelector<HTMLElement>(`.pane[data-pane="${tab}"]`);
    const active = document.activeElement;
    if (pane && active && active !== document.body && !pane.contains(active) && !active.closest(".tabs"))
      pane.focus({ preventScroll: true });
  }, [tab]);
  // The chat's Close button is for wide screens; here the tabs do that job.
  const closed = useApp2((s) => s.chatClosed);
  useEffect(() => {
    if (closed) setApp2({ chatClosed: false });
  }, [closed]);

  return (
    <div ref={root} className="eg2 phone" data-tab={tab}>
      <div className="panes">
        <aside className="pane chats" aria-label={PANE_WORDS.chats} data-pane="chats" tabIndex={-1}>
          <header className="pane-head">
            <h2>{PANE_WORDS.chats}</h2>
            <button
              type="button"
              className="icon-btn"
              title={PANE_WORDS.fold(PANE_WORDS.chats)}
              aria-label={PANE_WORDS.fold(PANE_WORDS.chats)}
              onClick={() => setTab("chat")}
            >
              <IconFold side="left" />
            </button>
          </header>
          <div className="pane-body">{props.chats}</div>
        </aside>
        <main className="pane chat" aria-label={PANE_WORDS.chat} data-pane="chat" tabIndex={-1}>
          {props.chat}
        </main>
        <section className="pane map" aria-label={PANE_WORDS.map} data-pane="map" tabIndex={-1}>
          {props.map}
        </section>
        <aside className="pane results" aria-label={PANE_WORDS.results} data-pane="results" tabIndex={-1}>
          <header className="pane-head">
            <h2>{PANE_WORDS.results}</h2>
          </header>
          <div className="pane-body">{props.results}</div>
        </aside>
      </div>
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
    </div>
  );
}
