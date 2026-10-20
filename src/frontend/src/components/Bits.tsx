// Small shared pieces: the wordmark, an aerial image the agent looked at, the verification badge, a copy button.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { chipUrl } from "../api/client";

export function Wordmark({ compact = false }: { compact?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2 font-mono font-medium text-phosphor">
      <svg viewBox="0 0 32 32" className="h-6 w-6" aria-hidden="true">
        <path d="M9 9 4 16l5 7M23 9l5 7-5 7" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="square" />
        <circle cx="16" cy="16" r="4" fill="currentColor" />
      </svg>
      <span className={compact ? "sr-only sm:not-sr-only" : ""}>earthgrep</span>
    </span>
  );
}

/** GET /api/v1/chips/{id}: the aerial image the agent looked at (frontend-contract 11.3). */
export function Chip({ id, alt, className = "" }: { id: string | null | undefined; alt: string; className?: string }) {
  return id ? <ChipImage key={id} id={id} alt={alt} className={className} /> : null;
}

function ChipImage({ id, alt, className }: { id: string; alt: string; className: string }) {
  const [state, setState] = useState<"loading" | "ok" | "failed">("loading");
  return (
    <span className={`relative block shrink-0 overflow-hidden rounded-md bg-raised ${className}`}>
      {state === "failed" ? (
        <span className="absolute inset-0 grid place-items-center text-[10px] text-muted">no image</span>
      ) : (
        <img
          src={chipUrl(id)}
          alt={alt}
          loading="lazy"
          onLoad={() => setState("ok")}
          onError={() => setState("failed")}
          className={`h-full w-full object-cover transition-opacity ${state === "ok" ? "opacity-100" : "opacity-0"}`}
        />
      )}
    </span>
  );
}

const BADGE: Record<string, string> = {
  confirmed: "bg-phosphor/15 text-phosphor ring-phosphor/50",
  rejected: "bg-pin/15 text-pin ring-pin/50",
  uncertain: "bg-amber/15 text-amber ring-amber/50",
};

export function Badge({ status }: { status: string }) {
  return (
    <span
      className={`inline-block rounded-full px-2 py-px font-mono text-[11px] ring-1 ${BADGE[status] ?? "text-ink-2 ring-line"}`}
    >
      {status}
    </span>
  );
}

export function Spinner() {
  return (
    <span
      aria-hidden="true"
      className="inline-block h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-phosphor/30 border-t-phosphor"
    />
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      onClick={() =>
        navigator.clipboard?.writeText(text).then(
          () => {
            setDone(true);
            setTimeout(() => setDone(false), 1500);
          },
          () => undefined,
        )
      }
      className="rounded px-1.5 py-0.5 text-[11px] text-ink-2 ring-1 ring-line hover:text-ink"
    >
      {done ? "Copied" : label}
    </button>
  );
}

/** A small text button: the app's secondary action. */
export function TextButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-md px-2.5 py-1 text-xs text-phosphor ring-1 ring-phosphor/40 hover:bg-phosphor/10"
    >
      {children}
    </button>
  );
}

/** A button that opens a small panel; it closes on a click elsewhere or Escape. */
export function Menu({
  label,
  title,
  align = "right",
  children,
}: {
  label: ReactNode;
  title: string;
  align?: "left" | "right";
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => !box.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  return (
    <div ref={box} className="relative">
      <button
        type="button"
        title={title}
        aria-label={title}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex items-center rounded-md px-1.5 py-1 text-ink-2 hover:text-ink"
      >
        {label}
      </button>
      {open && (
        <div
          className={`absolute top-full z-40 mt-1 w-72 max-w-[calc(100vw-1.5rem)] overflow-hidden rounded-lg bg-panel py-1 shadow-2xl ring-1 ring-line ${
            align === "right" ? "right-0" : "left-0"
          }`}
        >
          {children(() => setOpen(false))}
        </div>
      )}
    </div>
  );
}
