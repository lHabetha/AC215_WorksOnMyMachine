// The account wheel at the bottom left of the chats sidebar (and on its folded rail), and its menu: who is signed in,
// the cost switch (when the server shows costs), usage, the API key, admin pages, settings and billing (later), sign out.
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { signOut } from "../api/client";
import { PANE_WORDS } from "../lib/words";
import { IconWheel } from "./icons";
import { setApp2, useApp2 } from "./store";
import { ApiKeyPanel } from "./ApiKeyPanel";
import { UsagePanel } from "./UsagePanel";
import "./account.css";

export function AccountWheel() {
  const navigate = useNavigate();
  const user = useApp2((s) => s.user);
  const features = useApp2((s) => s.features);
  const showCost = useApp2((s) => s.showCost);
  const [at, setAt] = useState<{ left: number; bottom: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setAt(null), []);
  const [usageOpen, setUsageOpen] = useState(false);
  const closeUsage = useCallback(() => setUsageOpen(false), []);
  const [keyOpen, setKeyOpen] = useState(false);
  const closeKey = useCallback(() => setKeyOpen(false), []);

  // A plain panel, not an ARIA menu: Tab moves through it; it opens with focus on its first control.
  useEffect(() => {
    if (at) menu.current?.querySelector<HTMLElement>("button:not([disabled]), input")?.focus();
  }, [at]);
  useEffect(() => {
    if (!at) return;
    const away = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!menu.current?.contains(t) && !button.current?.contains(t)) close();
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      close();
      button.current?.focus();
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [at, close]);

  const toggle = () => {
    if (at) return close();
    const r = button.current!.getBoundingClientRect();
    // Above the wheel, kept inside the window (the rail is 52 px wide, so the menu opens to its right).
    setAt({ left: Math.max(8, Math.min(r.left, window.innerWidth - 248)), bottom: window.innerHeight - r.top + 6 });
  };

  return (
    <>
      <button
        ref={button}
        type="button"
        className="icon-btn account-btn"
        title={PANE_WORDS.account}
        aria-label={PANE_WORDS.account}
        aria-expanded={!!at}
        onClick={toggle}
      >
        <IconWheel />
        {user && <span className="account-name">{user.name || user.email}</span>}
      </button>
      {at && (
        <div
          ref={menu}
          className="account-menu"
          role="group"
          aria-label={PANE_WORDS.account}
          style={{ left: at.left, bottom: at.bottom }}
        >
          {user && (
            <div className="account-who">
              <strong>{user.name}</strong>
              <span>{user.email}</span>
              {user.role === "admin" && <span className="account-role">Admin</span>}
            </div>
          )}
          {features?.show_cost && (
            <label className="account-item account-switch">
              <span>Show cost</span>
              <input type="checkbox" checked={showCost} onChange={(e) => setApp2({ showCost: e.target.checked })} />
            </label>
          )}
          <button
            type="button"
            className="account-item"
            onClick={() => {
              close();
              setUsageOpen(true);
            }}
          >
            Usage
          </button>
          <button
            type="button"
            className="account-item"
            onClick={() => {
              close();
              setKeyOpen(true);
            }}
          >
            API key
          </button>
          {user?.role === "admin" && (
            <button type="button" className="account-item" onClick={() => navigate("/app/users")}>
              Manage users
            </button>
          )}
          <button type="button" className="account-item" disabled>
            Settings <span className="later">later</span>
          </button>
          <button type="button" className="account-item" disabled>
            Billing <span className="later">later</span>
          </button>
          <button
            type="button"
            className="account-item"
            onClick={() =>
              signOut()
                .catch(() => undefined)
                .finally(() => navigate("/try"))
            }
          >
            Sign out
          </button>
        </div>
      )}
      {usageOpen && <UsagePanel onClose={closeUsage} />}
      {keyOpen && <ApiKeyPanel onClose={closeKey} />}
    </>
  );
}
