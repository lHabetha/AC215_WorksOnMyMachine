// Small shared pieces: the earthgrep mark and wordmark, a copy button, a menu.
import { useEffect, useRef, useState, type ReactNode } from "react";

// earthgrep.com's mark: a pixel Earth between two chevrons, with a cursor.
export const EARTH =
  "M160 41h5v5h-5zM167 41h5v5h-5zM174 41h5v5h-5zM167 48h5v5h-5zM174 48h5v5h-5zM181 48h5v5h-5zM188 48h5v5h-5zM216 48h5v5h-5zM132 55h5v5h-5zM139 55h5v5h-5zM153 55h5v5h-5zM174 55h5v5h-5zM181 55h5v5h-5zM216 55h5v5h-5zM223 55h5v5h-5zM125 62h5v5h-5zM132 62h5v5h-5zM153 62h5v5h-5zM174 62h5v5h-5zM216 62h5v5h-5zM223 62h5v5h-5zM230 62h5v5h-5zM118 69h5v5h-5zM125 69h5v5h-5zM132 69h5v5h-5zM146 69h5v5h-5zM153 69h5v5h-5zM160 69h5v5h-5zM230 69h5v5h-5zM237 69h5v5h-5zM118 76h5v5h-5zM125 76h5v5h-5zM132 76h5v5h-5zM139 76h5v5h-5zM146 76h5v5h-5zM153 76h5v5h-5zM160 76h5v5h-5zM209 76h5v5h-5zM216 76h5v5h-5zM223 76h5v5h-5zM230 76h5v5h-5zM237 76h5v5h-5zM244 76h5v5h-5zM111 83h5v5h-5zM118 83h5v5h-5zM125 83h5v5h-5zM132 83h5v5h-5zM139 83h5v5h-5zM146 83h5v5h-5zM209 83h5v5h-5zM216 83h5v5h-5zM223 83h5v5h-5zM230 83h5v5h-5zM237 83h5v5h-5zM244 83h5v5h-5zM111 90h5v5h-5zM118 90h5v5h-5zM125 90h5v5h-5zM132 90h5v5h-5zM139 90h5v5h-5zM202 90h5v5h-5zM230 90h5v5h-5zM237 90h5v5h-5zM244 90h5v5h-5zM111 97h5v5h-5zM118 97h5v5h-5zM125 97h5v5h-5zM132 97h5v5h-5zM209 97h5v5h-5zM216 97h5v5h-5zM244 97h5v5h-5zM251 97h5v5h-5zM111 104h5v5h-5zM118 104h5v5h-5zM195 104h5v5h-5zM202 104h5v5h-5zM209 104h5v5h-5zM216 104h5v5h-5zM223 104h5v5h-5zM230 104h5v5h-5zM244 104h5v5h-5zM251 104h5v5h-5zM111 111h5v5h-5zM118 111h5v5h-5zM132 111h5v5h-5zM139 111h5v5h-5zM195 111h5v5h-5zM202 111h5v5h-5zM209 111h5v5h-5zM216 111h5v5h-5zM223 111h5v5h-5zM230 111h5v5h-5zM237 111h5v5h-5zM251 111h5v5h-5zM118 118h5v5h-5zM125 118h5v5h-5zM195 118h5v5h-5zM202 118h5v5h-5zM209 118h5v5h-5zM216 118h5v5h-5zM223 118h5v5h-5zM230 118h5v5h-5zM237 118h5v5h-5zM244 118h5v5h-5zM125 125h5v5h-5zM132 125h5v5h-5zM139 125h5v5h-5zM146 125h5v5h-5zM195 125h5v5h-5zM202 125h5v5h-5zM209 125h5v5h-5zM216 125h5v5h-5zM223 125h5v5h-5zM230 125h5v5h-5zM237 125h5v5h-5zM244 125h5v5h-5zM251 125h5v5h-5zM132 132h5v5h-5zM139 132h5v5h-5zM146 132h5v5h-5zM153 132h5v5h-5zM160 132h5v5h-5zM216 132h5v5h-5zM223 132h5v5h-5zM230 132h5v5h-5zM237 132h5v5h-5zM244 132h5v5h-5zM132 139h5v5h-5zM139 139h5v5h-5zM146 139h5v5h-5zM153 139h5v5h-5zM160 139h5v5h-5zM167 139h5v5h-5zM174 139h5v5h-5zM216 139h5v5h-5zM223 139h5v5h-5zM230 139h5v5h-5zM237 139h5v5h-5zM139 146h5v5h-5zM146 146h5v5h-5zM153 146h5v5h-5zM160 146h5v5h-5zM167 146h5v5h-5zM223 146h5v5h-5zM230 146h5v5h-5zM237 146h5v5h-5zM139 153h5v5h-5zM146 153h5v5h-5zM153 153h5v5h-5zM160 153h5v5h-5zM167 153h5v5h-5zM216 153h5v5h-5zM223 153h5v5h-5zM230 153h5v5h-5zM146 160h5v5h-5zM153 160h5v5h-5zM160 160h5v5h-5zM216 160h5v5h-5zM223 160h5v5h-5zM230 160h5v5h-5zM146 167h5v5h-5zM153 167h5v5h-5zM216 167h5v5h-5zM223 167h5v5h-5zM146 174h5v5h-5zM216 174h5v5h-5zM153 181h5v5h-5z";

export function Wordmark({ compact = false }: { compact?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2.5">
      <svg viewBox="34 36 344 152" className="h-[22px] w-auto" aria-hidden="true">
        <polyline points="84,77 48,121 84,165" fill="none" stroke="#36f56c" strokeWidth="13" strokeLinecap="square" />
        <path d={EARTH} fill="#36f56c" />
        <polyline
          points="281,77 313,121 281,165"
          fill="none"
          stroke="#36f56c"
          strokeWidth="13"
          strokeLinecap="square"
        />
        <rect x="321" y="173" width="53" height="13" fill="#36f56c" />
      </svg>
      <span
        className={`font-mono text-base leading-none font-medium text-phosphor ${compact ? "sr-only sm:not-sr-only" : ""}`}
      >
        earthgrep
      </span>
    </span>
  );
}

export function CopyButton({ text, className = "copy" }: { text: string; className?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className={className}
      onClick={() =>
        navigator.clipboard?.writeText(text).then(
          () => {
            setDone(true);
            setTimeout(() => setDone(false), 1500);
          },
          () => undefined,
        )
      }
    >
      {done ? "Copied" : "Copy"}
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
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex items-center rounded-md px-1 py-0.5 text-[13px] text-ink-2 hover:text-ink"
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

/** A small picture that moves on to the next source when one fails, so a list never shows broken images. */
export function Thumb({ srcs }: { srcs: string[] }) {
  const [i, setI] = useState(0);
  return (
    <img
      className="thumb"
      loading="lazy"
      decoding="async"
      alt=""
      src={srcs[Math.min(i, srcs.length - 1)]}
      onError={() => setI((n) => Math.min(n + 1, srcs.length - 1))}
    />
  );
}
