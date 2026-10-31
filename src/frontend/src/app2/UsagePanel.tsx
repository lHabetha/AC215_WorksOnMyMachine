// The usage panel, opened from the account menu: every query with its date and cost, newest first, and what they add
// up to over the last 7 days and in total. Drawn at the app's root, not in the chats sidebar that opens it: the wheel
// and touch then have only the panel's own list to scroll, never the sidebar or the map behind it.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { getUsage, type Schemas } from "../api/client";
import { usd } from "../lib/words";

type Usage = Schemas["UsagePage"];

const when = (iso: string) =>
  new Date(iso).toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });

export function UsagePanel({ onClose }: { onClose: () => void }) {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const close = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    let live = true;
    getUsage()
      .then((u) => live && setUsage(u))
      .catch(() => live && setFailed(true));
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

  const more = () => {
    if (!usage?.next_before) return;
    setBusy(true);
    getUsage(usage.next_before)
      .then((u) => setUsage({ ...u, queries: [...usage.queries, ...u.queries] }))
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  };

  const root = document.querySelector(".eg2");
  const panel = (
    <div className="usage-back" onPointerDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="usage-panel" role="dialog" aria-modal="true" aria-label="Usage">
        <header className="usage-head">
          <h2>Usage</h2>
          <button ref={close} type="button" className="usage-close" onClick={onClose}>
            Close
          </button>
        </header>
        {usage && (
          <dl className="usage-sums">
            <div>
              <dt>Last 7 days</dt>
              <dd>{usd(usage.last_7_days_usd)}</dd>
            </div>
            <div>
              <dt>Total</dt>
              <dd>{usd(usage.total_usd)}</dd>
            </div>
          </dl>
        )}
        <div className="usage-scroll">
          {failed && <p className="usage-note">Usage can't be loaded right now.</p>}
          {!usage && !failed && <p className="usage-note">Loading…</p>}
          {usage?.queries.length === 0 && <p className="usage-note">No queries yet.</p>}
          {!!usage?.queries.length && (
            <table className="usage-table">
              <thead>
                <tr>
                  <th scope="col">Query</th>
                  <th scope="col">Date</th>
                  <th scope="col">Cost</th>
                </tr>
              </thead>
              <tbody>
                {usage.queries.map((q) => (
                  <tr key={q.created_at}>
                    <td className={q.query === null ? "usage-gone" : undefined} title={q.query ?? undefined}>
                      {q.query ?? "Deleted chat"}
                    </td>
                    <td>{when(q.created_at)}</td>
                    <td>{usd(q.cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {usage?.next_before && (
            <button type="button" className="usage-more" disabled={busy} onClick={more}>
              {busy ? "Loading…" : "Show more"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
  return root ? createPortal(panel, root) : panel;
}
