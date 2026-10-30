// "/app2": the search agent v2 app, like ChatGPT with the map in the middle (01-final-proposal "The app").
// The frame (Shell) holds four panes, each its own component: ChatsPane, ChatPane, MapPane, ResultsPane.
import { useEffect } from "react";
import { useNavigate } from "react-router";
import { getSession, SessionExpired } from "../api/client";
import ChatPane from "../app2/ChatPane";
import ChatsPane, { ChatsRail } from "../app2/ChatsPane";
import MapPane from "../app2/MapPane";
import ResultsPane from "../app2/ResultsPane";
import Shell from "../app2/Shell";
import "../app2/app2.css";

export default function App2Page() {
  const navigate = useNavigate();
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
      chat={<ChatPane />}
      map={<MapPane />}
      results={<ResultsPane />}
    />
  );
}
