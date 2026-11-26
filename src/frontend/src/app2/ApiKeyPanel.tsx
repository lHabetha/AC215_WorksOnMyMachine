// The API key panel, opened from the account menu (API 1.3.12): the account's one key (its first characters), what
// API messages cost so far out of the account's limit, and create / regenerate / delete. The full key is shown once,
// right after it is made: the server keeps only its hash. Drawn like the usage panel, at the app's root.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { createApiKey, deleteApiKey, getApiKey, type Schemas } from "../api/client";
import { usd } from "../lib/words";

type KeyInfo = Schemas["ApiKeyInfo"];

const when = (iso: string | null | undefined) =>
  iso
    ? new Date(iso).toLocaleString("en-US", {
        month: "short",
        day: "numeric",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
      })
    : "never";

export function ApiKeyPanel({ onClose }: { onClose: () => void }) {
  const [info, setInfo] = useState<KeyInfo | null>(null);
  const [fresh, setFresh] = useState<string | null>(null); // the full key, only right after it was made
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<"regenerate" | "delete" | null>(null);
  const [copied, setCopied] = useState(false);
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let live = true;
    getApiKey()
      .then((k) => live && setInfo(k))
      .catch(() => live && setFailed("The API key can't be loaded right now."));
    close.current?.focus();
    return () => {
      live = false;
    };
  }, []);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  const make = () => {
    setBusy(true);
    setFailed(null);
    createApiKey()
      .then((k) => {
        setFresh(k.key);
        setInfo(k);
        setCopied(false);
      })
      .catch(() => setFailed("The key could not be made. Try again."))
      .finally(() => {
        setBusy(false);
        setConfirm(null);
      });
  };
  const remove = () => {
    setBusy(true);
    setFailed(null);
    deleteApiKey()
      .then(() => getApiKey())
      .then((k) => {
        setInfo(k);
        setFresh(null);
      })
      .catch(() => setFailed("The key could not be deleted. Try again."))
      .finally(() => {
        setBusy(false);
        setConfirm(null);
      });
  };
  const copy = () => {
    if (!fresh) return;
    navigator.clipboard
      ?.writeText(fresh)
      .then(() => setCopied(true))
      .catch(() => undefined);
  };

  const origin = typeof window === "undefined" ? "" : window.location.origin;
  const example = `curl -s ${origin}/api/v1/agent/messages \\
  -H "Authorization: Bearer ${fresh ?? "YOUR_KEY"}" \\
  -H "Content-Type: application/json" \\
  -d '{"agent": "default", "text": "solar farms in Arizona", "wait_s": 60}'`;

  const root = typeof document === "undefined" ? null : document.querySelector(".eg2");
  const panel = (
    <div className="usage-back" onPointerDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="usage-panel apikey-panel" role="dialog" aria-modal="true" aria-label="API key">
        <header className="usage-head">
          <h2>API key</h2>
          <button ref={close} type="button" className="usage-close" onClick={onClose}>
            Close
          </button>
        </header>
        {info && (
          <dl className="usage-sums">
            <div>
              <dt>Spent</dt>
              <dd>{usd(info.spent_usd)}</dd>
            </div>
            <div>
              <dt>Limit</dt>
              <dd>{usd(info.limit_usd)}</dd>
            </div>
            <div>
              <dt>Left</dt>
              <dd>{usd(info.left_usd)}</dd>
            </div>
          </dl>
        )}
        <div className="usage-scroll apikey-body">
          {failed && <p className="usage-note apikey-error">{failed}</p>}
          {!info && !failed && <p className="usage-note">Loading…</p>}
          {info && (
            <>
              <p className="apikey-text">
                One key per account. Use it to ask the agent from your own code. All API messages together can cost at
                most {usd(info.limit_usd)}. A new key keeps what the old one spent. API chats also show up in your chat
                list.
              </p>
              {fresh && (
                <div className="apikey-fresh">
                  <p>Copy your key now. It is shown only once.</p>
                  <div className="apikey-row">
                    <input
                      readOnly
                      value={fresh}
                      aria-label="Your new API key"
                      onFocus={(e) => e.currentTarget.select()}
                    />
                    <button type="button" className="usage-more apikey-btn" onClick={copy}>
                      {copied ? "Copied" : "Copy"}
                    </button>
                  </div>
                </div>
              )}
              {info.exists ? (
                <dl className="apikey-facts">
                  <div>
                    <dt>Key</dt>
                    <dd>
                      <code>{info.prefix}…</code>
                    </dd>
                  </div>
                  <div>
                    <dt>Made</dt>
                    <dd>{when(info.created_at)}</dd>
                  </div>
                  <div>
                    <dt>Last used</dt>
                    <dd>{when(info.last_used_at)}</dd>
                  </div>
                </dl>
              ) : (
                <p className="usage-note">You have no API key.</p>
              )}
              <div className="apikey-actions">
                {!info.exists && (
                  <button type="button" className="usage-more apikey-btn primary" disabled={busy} onClick={make}>
                    {busy ? "Making…" : "Make a key"}
                  </button>
                )}
                {info.exists && confirm === null && (
                  <>
                    <button
                      type="button"
                      className="usage-more apikey-btn"
                      disabled={busy}
                      onClick={() => setConfirm("regenerate")}
                    >
                      Regenerate
                    </button>
                    <button
                      type="button"
                      className="usage-more apikey-btn"
                      disabled={busy}
                      onClick={() => setConfirm("delete")}
                    >
                      Delete
                    </button>
                  </>
                )}
                {confirm && (
                  <>
                    <span className="apikey-confirm">
                      {confirm === "regenerate"
                        ? "The old key stops working at once."
                        : "The key stops working at once."}
                    </span>
                    <button
                      type="button"
                      className="usage-more apikey-btn primary"
                      disabled={busy}
                      onClick={confirm === "regenerate" ? make : remove}
                    >
                      {confirm === "regenerate" ? "Yes, regenerate" : "Yes, delete"}
                    </button>
                    <button type="button" className="usage-more apikey-btn" onClick={() => setConfirm(null)}>
                      Cancel
                    </button>
                  </>
                )}
              </div>
              <p className="apikey-text">
                Ask the agent like this. The answer has the agent&apos;s text and the results as JSON. If the agent
                needs more than 60 seconds, you get a <code>message_id</code>: ask again with{" "}
                <code>GET /api/v1/agent/messages/&#123;message_id&#125;</code>.
              </p>
              <pre className="apikey-example">{example}</pre>
            </>
          )}
        </div>
      </div>
    </div>
  );
  return root ? createPortal(panel, root) : panel;
}
