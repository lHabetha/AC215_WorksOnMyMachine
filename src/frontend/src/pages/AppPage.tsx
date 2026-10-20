// "/app" and "/app/c/:conversationId": the product (frontend-contract 3.2). Desktop: chat left, map in the middle,
// results right. Phones: map on top, chat or results below.
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { getSession, SessionExpired, signOut, type CheckData, type Health } from "../api/client";
import { Menu, Wordmark } from "../components/Bits";
import Chat from "../components/Chat";
import MapView, { type Selection } from "../components/MapView";
import ResultsList from "../components/ResultsList";
import SiteDetails from "../components/SiteDetails";
import { regionWords, useConcepts, useHealth, useRegions } from "../lib/catalog";
import { loadAll } from "../state/conversations";
import { viewOf } from "../state/events";
import { useConversation } from "../state/useConversation";

// Only with mocks; otherwise this import is not in the bundle.
const DevPanel = import.meta.env.VITE_USE_MOCKS === "true" ? lazy(() => import("../mocks/DevPanel")) : null;
const NO_CHECKS: Record<string, CheckData> = {};

export default function AppPage() {
  const { conversationId } = useParams();
  const navigate = useNavigate();
  // One workspace per conversation. When the URL names another one (a past chat, the back button), mount it fresh;
  // the URL catching up with a new chat's id after its first message changes nothing.
  const [current, setCurrent] = useState(() => conversationId ?? crypto.randomUUID());
  const [seen, setSeen] = useState(conversationId);
  if (conversationId !== seen) {
    setSeen(conversationId);
    if (conversationId && conversationId !== current) setCurrent(conversationId);
  }
  return (
    <Workspace
      key={current}
      id={current}
      inUrl={conversationId === current}
      onNew={() => {
        setCurrent(crypto.randomUUID());
        navigate("/app");
      }}
    />
  );
}

function Workspace({ id, inUrl, onNew }: { id: string; inUrl: boolean; onNew: () => void }) {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { conv, send, resume, busy } = useConversation(id);
  const regions = useRegions();
  const concepts = useConcepts();
  const health = useHealth();

  // The app needs a session: without one, sign in and come back here (the draft is kept).
  useEffect(() => {
    let live = true;
    const toTry = () => live && navigate("/try", { replace: true, state: { next: pathname } });
    getSession()
      .then((s) => !s.authenticated && toTry())
      .catch((e: unknown) => e instanceof SessionExpired && toTry());
    return () => {
      live = false;
    };
    // Once, when the workspace opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A new chat gets its own URL with its first message, so a reload comes back to it.
  useEffect(() => {
    if (conv.turns.length && !inUrl) navigate(`/app/c/${conv.id}`, { replace: true });
  }, [conv.turns.length, conv.id, inUrl, navigate]);

  const views = conv.turns.map((t) => viewOf(t.events));
  const [pinned, setPinned] = useState<number | null>(null); // a past turn's results on the map; null = the latest
  const shown = pinned ?? conv.turns.length - 1;
  const view = views[shown] ?? null;
  const results = view?.results ?? null;
  const sites = useMemo(
    () => [...(results?.sites.features ?? [])].sort((a, b) => a.properties.rank - b.properties.rank),
    [results],
  );
  const checks = view?.checks ?? NO_CHECKS;
  const searchedIds = results?.stats?.regions ?? view?.plan?.regions ?? [];
  const searched = regions.filter((r) => searchedIds.includes(r.id));

  const [selected, setSelected] = useState<Selection | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  const site = (selected && sites.find((s) => s.properties.site_id === selected.id)) || null;
  const [tab, setTab] = useState<"chat" | "results">("chat"); // phones
  const [listOpen, setListOpen] = useState(true); // desktop

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setSelected(null);
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);

  const sendMessage = (text: string) => {
    setPinned(null);
    setSelected(null);
    setTab("chat");
    send(text);
  };
  const show = (turn: number) => {
    setPinned(turn === conv.turns.length - 1 ? null : turn);
    setSelected(null);
  };
  const pick = (siteId: string | null, via: Selection["via"]) => setSelected(siteId ? { id: siteId, via } : null);

  const list = (
    <ResultsList
      sites={sites}
      checks={checks}
      regions={regions}
      selectedId={site?.properties.site_id ?? null}
      hoveredId={hovered}
      onSelect={(siteId) => pick(siteId, "list")}
      onHover={setHovered}
    />
  );

  return (
    <div className="flex h-dvh flex-col bg-ground text-ink">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3 md:px-4">
        <Link to="/" aria-label="Earthgrep home">
          <Wordmark compact />
        </Link>
        {DevPanel && (
          <Suspense fallback={null}>
            <DevPanel onSend={sendMessage} />
          </Suspense>
        )}
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={onNew}
            className="rounded-md px-2.5 py-1 text-xs text-ink ring-1 ring-line hover:ring-phosphor/50"
          >
            New chat
          </button>
          <Menu title="Past chats and sign out" label={<span className="px-1 text-base leading-none">☰</span>}>
            {(close) => (
              <PastChats
                current={conv.id}
                onOpen={(cid) => {
                  close();
                  navigate(`/app/c/${cid}`);
                }}
                onSignOut={() => {
                  close();
                  signOut()
                    .catch(() => undefined)
                    .finally(() => navigate("/try"));
                }}
              />
            )}
          </Menu>
          <HealthDot health={health} />
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        <section className="relative h-[42dvh] shrink-0 md:order-2 md:h-auto md:min-w-0 md:flex-1">
          <MapView
            sites={sites}
            checks={checks}
            resultId={results?.result_id ?? null}
            bbox={results?.bbox ?? null}
            searched={searched}
            label={searchedIds.length ? `Searched ${regionWords(regions, searchedIds)}` : null}
            selected={selected}
            hovered={hovered}
            onSelect={(siteId) => pick(siteId, "map")}
            onHover={setHovered}
          />
          {!listOpen && sites.length > 0 && (
            <button
              type="button"
              onClick={() => setListOpen(true)}
              className="absolute top-3 right-3 hidden rounded-md bg-panel px-3 py-1.5 text-xs text-ink ring-1 ring-line md:block"
            >
              Results ({sites.length})
            </button>
          )}
          {site && (
            <div className="fixed inset-x-0 bottom-0 z-30 max-h-[58dvh] md:absolute md:inset-x-auto md:bottom-3 md:left-3 md:max-h-[calc(100%-1.5rem)] md:w-[340px] [&>section]:max-h-[inherit]">
              <SiteDetails site={site} checks={checks} regions={regions} onClose={() => setSelected(null)} />
            </div>
          )}
        </section>

        <section className="flex min-h-0 flex-1 flex-col border-line md:order-1 md:w-[380px] md:flex-none md:border-r lg:w-[400px]">
          <nav className="flex shrink-0 border-b border-line text-xs md:hidden">
            {(["chat", "results"] as const).map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTab(t)}
                className={`flex-1 py-2 ${tab === t ? "border-b-2 border-phosphor text-ink" : "text-muted"}`}
              >
                {t === "chat" ? "Chat" : `Results (${sites.length})`}
              </button>
            ))}
          </nav>
          <div className={`min-h-0 flex-1 flex-col ${tab === "chat" ? "flex" : "hidden md:flex"}`}>
            <Chat
              conv={conv}
              views={views}
              regions={regions}
              concepts={concepts}
              health={health}
              busy={busy}
              shown={shown}
              onSend={sendMessage}
              onShow={show}
              onSelect={(turn, siteId) => {
                show(turn);
                pick(siteId, "list");
              }}
              onResume={resume}
            />
          </div>
          <div className={`min-h-0 flex-1 overflow-y-auto md:hidden ${tab === "results" ? "block" : "hidden"}`}>
            {list}
          </div>
        </section>

        {listOpen && (
          <aside className="hidden min-h-0 w-[300px] shrink-0 flex-col border-l border-line md:order-3 md:flex">
            <header className="flex items-center justify-between border-b border-line px-3 py-2 text-xs">
              <span className="text-ink-2">
                Results <span className="font-mono text-muted">({sites.length})</span>
              </span>
              <button type="button" onClick={() => setListOpen(false)} className="text-muted hover:text-ink">
                Hide
              </button>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto">{list}</div>
          </aside>
        )}
      </div>
    </div>
  );
}

function PastChats({
  current,
  onOpen,
  onSignOut,
}: {
  current: string;
  onOpen: (id: string) => void;
  onSignOut: () => void;
}) {
  const chats = loadAll(); // this browser only (contract 3.3)
  return (
    <>
      <p className="px-3 pt-1.5 pb-1 text-[11px] text-muted">Past chats in this browser</p>
      {chats.length === 0 && <p className="px-3 py-1.5 text-xs text-ink-2">None yet.</p>}
      <div className="max-h-72 overflow-y-auto">
        {chats.map((c) => (
          <button
            key={c.id}
            type="button"
            onClick={() => onOpen(c.id)}
            className={`flex w-full items-baseline justify-between gap-3 px-3 py-1.5 text-left text-xs hover:bg-raised ${
              c.id === current ? "text-phosphor" : "text-ink"
            }`}
          >
            <span className="truncate">{c.title}</span>
            <span className="shrink-0 font-mono text-[10px] text-muted">
              {new Date(c.updated_at).toLocaleDateString("en-US", { month: "short", day: "numeric" })}
            </span>
          </button>
        ))}
      </div>
      <button
        type="button"
        onClick={onSignOut}
        className="mt-1 w-full border-t border-line px-3 py-2 text-left text-xs text-ink-2 hover:bg-raised"
      >
        Sign out
      </button>
    </>
  );
}

function HealthDot({ health }: { health: Health | null }) {
  const color = !health
    ? "bg-muted"
    : health.status === "down"
      ? "bg-pin"
      : health.status === "ok" && health.search === "up"
        ? "bg-phosphor"
        : "bg-amber";
  const title = health ? `Service ${health.status}, search ${health.search}` : "Status unknown";
  return (
    <span role="img" aria-label={title} title={title} className={`mx-1.5 h-2 w-2 shrink-0 rounded-full ${color}`} />
  );
}
