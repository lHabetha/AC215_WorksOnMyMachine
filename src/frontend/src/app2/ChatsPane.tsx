// The chats sidebar (left) and its folded rail. P41 placeholder; P42 fills it: server chats grouped by date, rename,
// delete, and the account wheel's menu.
import { PANE_WORDS } from "../lib/words";
import { IconNew, IconWheel } from "./icons";

const PLACEHOLDER = ["Golf courses in Massachusetts", "Solar farms near Austin", "Runways in Colorado"];

export default function ChatsPane() {
  return (
    <div className="chats-body">
      <button type="button" className="new-chat">
        <IconNew /> {PANE_WORDS.newChat}
      </button>
      <ul className="chat-list">
        {PLACEHOLDER.map((t, i) => (
          <li key={t}>
            <button type="button" className="chat-item" aria-current={i === 0 ? "page" : undefined}>
              {t}
            </button>
          </li>
        ))}
      </ul>
      <div className="account">
        <AccountWheel />
      </div>
    </div>
  );
}

/** What the folded chats rail shows under its open button. */
export function ChatsRail() {
  return (
    <>
      <button type="button" className="icon-btn" title={PANE_WORDS.newChat} aria-label={PANE_WORDS.newChat}>
        <IconNew />
      </button>
      <span className="rail-fill" />
      <AccountWheel />
    </>
  );
}

function AccountWheel() {
  return (
    <button type="button" className="icon-btn" title={PANE_WORDS.account} aria-label={PANE_WORDS.account}>
      <IconWheel />
    </button>
  );
}
