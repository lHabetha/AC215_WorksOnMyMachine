// "/app2": the search agent v2 app, like ChatGPT with the map in the middle (01-final-proposal "The app").
// The frame (Shell: the map with chat and results cards over it; tabs on phones) holds four panes, each its own
// component: ChatsPane, ChatPane, MapPane, ResultsPane.
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { getSession, SessionExpired } from "../api/client";
import ChatPane from "../app2/ChatPane";
import ChatsPane from "../app2/ChatsPane";
import MapPane from "../app2/MapPane";
import ResultsPane from "../app2/ResultsPane";
import Shell, { type PhoneTab } from "../app2/Shell";
import VersionBanner from "../app2/VersionBanner";
import { usePicked } from "../app2/results";
import { chatsChanged, getApp2, setApp2, useApp2 } from "../app2/store";
import { useChat } from "../app2/useChat";
import { useWaldo } from "../app2/waldo";
import "../app2/app2.css";

export default function App2Page() {
  const navigate = useNavigate();
  const { chatId = null } = useParams();
  const [tab, setTab] = useState<PhoneTab>("chat");
  const chat = useChat(chatId, {
    onCreated: (id) => {
      navigate(`/app2/c/${id}`, { replace: true });
      chatsChanged(); // the new chat goes into the list
    },
    onSessionLost: () => navigate("/try", { state: { next: location.pathname } }),
  });
  // A turn ended: the chat moves up the list (and may have a new title).
  const [wasBusy, setWasBusy] = useState(chat.busy);
  if (wasBusy !== chat.busy) {
    setWasBusy(chat.busy);
    if (!chat.busy) queueMicrotask(chatsChanged);
  }
  const listedCount = usePicked().places.length;
  // Another chat (or the browser's back button) brings a closed chat card back.
  useEffect(() => setApp2({ chatClosed: false }), [chatId]);
  const reveal = useApp2((s) => s.reveal);
  // Asked to bring the results into view: on phones that is the Results tab.
  const [seenReveal, setSeenReveal] = useState(reveal);
  if (reveal !== seenReveal) {
    setSeenReveal(reveal);
    setTab("results");
  }
  // The "find Waldo" easter egg hid its hiker: on phones that is the Map tab.
  const hides = useWaldo().hides;
  const [seenHides, setSeenHides] = useState(hides);
  if (hides !== seenHides) {
    setSeenHides(hides);
    setTab("map");
  }
  // A place picked in the results or on the map is a click on its search: the next message is about that search.
  const selected = useApp2((s) => s.selected);
  const { pickSearch } = chat;
  useEffect(() => {
    const v = getApp2().view;
    const round = v && (v.show?.round_id ?? v.latestRound[v.searches?.active_search_id ?? ""]);
    const searchId = round ? v.rounds[round]?.search_id : undefined;
    if (selected && searchId) pickSearch(searchId);
  }, [selected, pickSearch]);
  // Escape lets go of the picked place (not while typing, nor when that Esc closed the large image).
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "Escape" && !t?.closest("textarea, input, dialog")) setApp2({ selected: null });
    };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  // The app needs a session: without one, sign in and come back here.
  useEffect(() => {
    let live = true;
    const toTry = () => live && navigate("/try", { replace: true, state: { next: location.pathname } });
    getSession()
      .then((s) => {
        if (!s.authenticated || s.user?.email_verified === false) return toTry(); // /try: "check your inbox"
        if (live) setApp2({ user: s.user ?? null, features: s.features ?? null });
      })
      .catch((e: unknown) => e instanceof SessionExpired && toTry());
    return () => {
      live = false;
    };
  }, [navigate]);

  return (
    <>
      <Shell
        tab={tab}
        onTab={setTab}
        chats={<ChatsPane onPick={() => setTab("chat")} />}
        chat={
          <ChatPane
            turns={chat.turns}
            loading={chat.loading}
            missing={chat.missing}
            busy={chat.busy}
            onSend={chat.send}
            onStop={chat.stop}
            onPickSearch={chat.pickSearch}
            onRetry={chat.retry}
            onReload={chat.reload}
            about={chat.picked}
            agent={chat.agent}
            agentLocked={chat.agentLocked}
            onPickAgent={chat.chooseAgent}
          />
        }
        map={<MapPane />}
        results={<ResultsPane onPick={() => setTab("map")} onDraft={() => setTab("chat")} />}
        resultsCount={listedCount}
        reveal={reveal}
      />
      <VersionBanner />
    </>
  );
}
