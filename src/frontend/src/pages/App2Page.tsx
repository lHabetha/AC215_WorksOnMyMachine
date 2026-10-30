// "/app2": the search agent v2 app, like ChatGPT with the map in the middle (01-final-proposal "The app").
// The frame (Shell) holds four panes, each its own component: ChatsPane, ChatPane, MapPane, ResultsPane.
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { getSession, SessionExpired } from "../api/client";
import ChatPane from "../app2/ChatPane";
import ChatsPane, { ChatsRail } from "../app2/ChatsPane";
import MapPane from "../app2/MapPane";
import ResultsPane from "../app2/ResultsPane";
import Shell, { type PhoneTab } from "../app2/Shell";
import { useMarksLoader } from "../app2/marks";
import { usePicked } from "../app2/results";
import { chatsChanged, setApp2 } from "../app2/store";
import { useChat } from "../app2/useChat";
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
  useMarksLoader(chatId);
  // Escape lets go of the picked place (not while typing).
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "Escape" && !t?.closest("textarea, input")) setApp2({ selected: null });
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
        if (!s.authenticated) return toTry();
        if (live) setApp2({ user: s.user ?? null, features: s.features ?? null });
      })
      .catch((e: unknown) => e instanceof SessionExpired && toTry());
    return () => {
      live = false;
    };
  }, [navigate]);

  return (
    <Shell
      tab={tab}
      onTab={setTab}
      chats={<ChatsPane onPick={() => setTab("chat")} />}
      chatsRail={<ChatsRail />}
      chat={
        <ChatPane
          turns={chat.turns}
          loading={chat.loading}
          missing={chat.missing}
          busy={chat.busy}
          onSend={chat.send}
          onStop={chat.stop}
          onPickSearch={chat.pickSearch}
        />
      }
      map={<MapPane />}
      results={<ResultsPane onPick={() => setTab("map")} />}
      resultsCount={listedCount}
    />
  );
}
