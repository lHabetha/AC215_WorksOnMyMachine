// The chats sidebar (left) and its folded rail: the user's chats from the server grouped by date, a new chat, rename
// and delete (with a confirm) on each, the open chat highlighted, and the account wheel's menu at the bottom left.
// The open chat is the URL (/app2/c/:chatId).
import { Fragment, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { useNavigate, useParams } from "react-router";
import { deleteChat, listChats, renameChat, SessionExpired, type ChatSummary } from "../api/client";
import { PANE_WORDS } from "../lib/words";
import { cleanTitle, groupChats } from "./chats";
import { AccountWheel } from "./AccountMenu";
import { IconNew } from "./icons";
import { setApp2, useApp2 } from "./store";
import "./chats.css";

type Load = { state: "loading" } | { state: "failed" } | { state: "ok"; chats: ChatSummary[] };

export default function ChatsPane({ onPick }: { onPick?: () => void }) {
  const navigate = useNavigate();
  const { chatId } = useParams();
  const version = useApp2((s) => s.chatsVersion);
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [tries, setTries] = useState(0);

  useEffect(() => {
    let live = true;
    listChats()
      .then((r) => live && setLoad({ state: "ok", chats: r.chats }))
      .catch((e: unknown) => {
        if (!live) return;
        if (e instanceof SessionExpired) navigate("/try", { replace: true, state: { next: location.pathname } });
        else setLoad((l) => (l.state === "ok" ? l : { state: "failed" }));
      });
    return () => {
      live = false;
    };
    // A new chat (chatId changes) or chatsChanged() loads the list again.
  }, [version, chatId, tries, navigate]);

  const chatClosed = useApp2((s) => s.chatClosed);
  const open = (id: string | null) => {
    setApp2(id !== (chatId ?? null) ? { view: null, chatClosed: false } : { chatClosed: false });
    navigate(id ? `/app2/c/${id}` : "/app2");
    onPick?.();
  };
  const patch = (fn: (cs: ChatSummary[]) => ChatSummary[]) =>
    setLoad((l) => (l.state === "ok" ? { state: "ok", chats: fn(l.chats) } : l));

  return (
    <div className="chats-body">
      <button type="button" className="new-chat" onClick={() => open(null)}>
        <IconNew /> {PANE_WORDS.newChat}
      </button>
      {load.state === "loading" && <p className="chats-note">Loading chats…</p>}
      {load.state === "failed" && (
        <p className="chats-note">
          Couldn't load your chats.{" "}
          <button type="button" className="link-btn" onClick={() => setTries((t) => t + 1)}>
            Try again
          </button>
        </p>
      )}
      {load.state === "ok" && !load.chats.length && <p className="chats-note">No chats yet.</p>}
      {chatClosed && !(load.state === "ok" && load.chats.some((c) => c.id === chatId)) && <ReopenNote as="div" />}
      {load.state === "ok" &&
        groupChats(load.chats).map((g) => (
          <section key={g.group} className="chat-group" aria-label={g.group}>
            <h3>{g.group}</h3>
            <ul className="chat-list">
              {g.chats.map((c) => (
                <Fragment key={c.id}>
                  {chatClosed && c.id === chatId && <ReopenNote as="li" />}
                  <ChatRow
                    chat={c}
                    active={c.id === chatId}
                    onOpen={() => open(c.id)}
                    onRenamed={(t) => patch((cs) => cs.map((x) => (x.id === c.id ? { ...x, title: t } : x)))}
                    onDeleted={() => {
                      patch((cs) => cs.filter((x) => x.id !== c.id));
                      if (c.id === chatId) open(null);
                    }}
                  />
                </Fragment>
              ))}
            </ul>
          </section>
        ))}
      <div className="account">
        <AccountWheel />
      </div>
    </div>
  );
}

/** Above the open chat while "See all" or the chat's fold button has closed it: the way back. Takes the keyboard's
 * focus, since the button that closed the chat has gone. */
function ReopenNote({ as: Tag }: { as: "li" | "div" }) {
  const button = useRef<HTMLButtonElement>(null);
  const why = useApp2((s) => s.chatClosed);
  useEffect(() => button.current?.focus(), []);
  return (
    <Tag className="chat-reopen">
      <span role="status">{why === "user" ? PANE_WORDS.chatFolded : PANE_WORDS.chatClosed}</span>
      <button
        ref={button}
        type="button"
        onClick={() => {
          setApp2({ chatClosed: false });
          requestAnimationFrame(() => document.querySelector<HTMLElement>(".composer textarea")?.focus());
        }}
      >
        {PANE_WORDS.reopenChat}
      </button>
    </Tag>
  );
}

function ChatRow(props: {
  chat: ChatSummary;
  active: boolean;
  onOpen: () => void;
  onRenamed: (title: string) => void;
  onDeleted: () => void;
}) {
  const { chat } = props;
  const [mode, setMode] = useState<"idle" | "menu" | "rename" | "confirm" | "busy">("idle");
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState(chat.title);

  const save = () => {
    const t = cleanTitle(draft);
    if (!t || t === chat.title) return setMode("idle");
    setMode("busy");
    renameChat(chat.id, t)
      .then(() => {
        props.onRenamed(t);
        setError(null);
        setMode("idle");
      })
      .catch(() => {
        setError("Couldn't rename it. Try again.");
        setMode("idle");
      });
  };
  const remove = () => {
    setMode("busy");
    deleteChat(chat.id)
      .then(props.onDeleted)
      .catch(() => {
        setError("Couldn't delete it. Try again.");
        setMode("idle");
      });
  };
  const keys = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") save();
    if (e.key === "Escape") setMode("idle");
  };

  return (
    <li className="chat-row" data-mode={mode}>
      {mode === "rename" ? (
        <input
          className="chat-rename"
          aria-label="Chat name"
          value={draft}
          maxLength={200}
          autoFocus
          onFocus={(e) => e.currentTarget.select()}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={keys}
          onBlur={save}
        />
      ) : (
        <div className="chat-line">
          <button
            type="button"
            className="chat-item"
            aria-current={props.active ? "page" : undefined}
            title={chat.title}
            onClick={props.onOpen}
          >
            {chat.title || "Untitled chat"}
          </button>
          <button
            type="button"
            className="icon-btn chat-more"
            aria-label={`More for ${chat.title}`}
            aria-expanded={mode === "menu"}
            onClick={() => setMode(mode === "menu" ? "idle" : "menu")}
          >
            <span aria-hidden="true">⋯</span>
          </button>
        </div>
      )}
      {mode === "menu" && (
        <div className="chat-actions">
          <button
            type="button"
            onClick={() => {
              setDraft(chat.title);
              setMode("rename");
            }}
          >
            Rename
          </button>
          <button type="button" className="danger" onClick={() => setMode("confirm")}>
            Delete
          </button>
        </div>
      )}
      {(mode === "confirm" || mode === "busy") && (
        <div className="chat-confirm" role="alertdialog" aria-label="Delete this chat?">
          <span>Delete this chat? A running search in it stops.</span>
          <button type="button" className="danger" onClick={remove} disabled={mode === "busy"} autoFocus>
            Delete
          </button>
          <button type="button" onClick={() => setMode("idle")} disabled={mode === "busy"}>
            Cancel
          </button>
        </div>
      )}
      {error && (
        <p className="chats-note" role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

/** What the folded chats rail shows under its open button. */
export function ChatsRail({ onNew }: { onNew?: () => void }) {
  const navigate = useNavigate();
  return (
    <>
      <button
        type="button"
        className="icon-btn"
        title={PANE_WORDS.newChat}
        aria-label={PANE_WORDS.newChat}
        onClick={() => {
          setApp2({ view: null });
          navigate("/app2");
          onNew?.();
        }}
      >
        <IconNew />
      </button>
      <span className="rail-fill" />
      <AccountWheel />
    </>
  );
}
