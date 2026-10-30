// The account wheel at the bottom left of the chats sidebar (and on its folded rail). Its menu comes next.
import { PANE_WORDS } from "../lib/words";
import { IconWheel } from "./icons";

export function AccountWheel() {
  return (
    <button type="button" className="icon-btn" title={PANE_WORDS.account} aria-label={PANE_WORDS.account}>
      <IconWheel />
    </button>
  );
}
