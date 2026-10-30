// "/app2": the search agent v2 app, like ChatGPT with the map in the middle (01-final-proposal "The app").
// The frame (Shell) holds four panes, each its own component: ChatsPane, ChatPane, MapPane, ResultsPane.
import { useEffect } from "react";
import { useNavigate, useParams } from "react-router";
import { getSession, SessionExpired } from "../api/client";
import ChatPane from "../app2/ChatPane";
import ChatsPane, { ChatsRail } from "../app2/ChatsPane";
import MapPane from "../app2/MapPane";
import ResultsPane from "../app2/ResultsPane";
import Shell from "../app2/Shell";
import { useChat } from "../app2/useChat";
import "../app2/app2.css";

export default function App2Page() {
  const navigate = useNavigate();
  const { chatId = null } = useParams();
  const chat = useChat(chatId, {
    onCreated: (id) => navigate(`/app2/c/${id}`, { replace: true }),
    onSessionLost: () => navigate("/try", { state: { next: location.pathname } }),
  });
  // The app needs a session: without one, sign in and come back here.
  useEffect(() => {
    let live = true;
    const toTry = () => live && navigate("/try", { replace: true, state: { next: location.pathname } });
    getSession()
      .then((s) => !s.authenticated && toTry())
      .catch((e: unknown) => e instanceof SessionExpired && toTry());
    return () => {
      live = false;
    };
  }, [navigate]);

  return (
    <Shell
      chats={<ChatsPane />}
      chatsRail={<ChatsRail />}
      chat={
        <ChatPane
          turns={chat.turns}
          loading={chat.loading}
          missing={chat.missing}
          busy={chat.busy}
          onSend={chat.send}
          onStop={chat.stop}
        />
      }
      map={<MapPane />}
      results={<ResultsPane />}
    />
  );
}
