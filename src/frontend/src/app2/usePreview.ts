// The hover / focus timing of the results sidebar's image preview (ResultPreview.tsx draws it).
import { useCallback, useEffect, useRef, useState, type FocusEvent, type PointerEvent } from "react";
import { prefetchFirst } from "./imageryPrefetch";
import { canHover, PREVIEW_DELAY_MS, PREVIEW_ID, previewSpot } from "./preview";
import type { Listed } from "./turn";

export interface Shown {
  p: Listed;
  left: number;
  top: number;
}

/** Handlers for a row and the card to draw. */
export function useResultPreview() {
  const [shown, setShown] = useState<Shown | null>(null);
  const timer = useRef<number | null>(null);

  const hide = useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    setShown(null);
  }, []);

  const later = useCallback(
    (p: Listed, el: HTMLElement) => {
      hide();
      timer.current = window.setTimeout(() => {
        if (!el.isConnected) return;
        prefetchFirst(p.place_id); // likely picked next: its year imagery first

        const r = el.getBoundingClientRect();
        // Beside the sidebar (pinned or peeking), level with the row.
        const left = el.closest(".pane.results")?.getBoundingClientRect().left ?? r.left;
        const row = { left, top: r.top, height: r.height };
        setShown({ p, ...previewSpot(row, { width: window.innerWidth, height: window.innerHeight }) });
      }, PREVIEW_DELAY_MS);
    },
    [hide],
  );

  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && hide();
    document.addEventListener("keydown", esc);
    // Any scroll (the list, the page) moves the row away from the card. A card still waiting is kept: focusing a
    // row with Tab scrolls it into view, and the card is placed by where the row is when it shows.
    const scrolled = () => setShown(null);
    document.addEventListener("scroll", scrolled, true);
    window.addEventListener("resize", hide);
    return () => {
      document.removeEventListener("keydown", esc);
      document.removeEventListener("scroll", scrolled, true);
      window.removeEventListener("resize", hide);
      hide();
    };
  }, [hide]);

  const rowProps = (p: Listed) => ({
    onPointerEnter: (e: PointerEvent<HTMLElement>) => {
      if (e.pointerType !== "touch" && canHover()) later(p, e.currentTarget);
    },
    onPointerLeave: hide,
    onPointerDown: hide,
    onFocus: (e: FocusEvent<HTMLElement>) => {
      // Keyboard focus only: a click focuses too, and the pointer handlers own that case.
      if (canHover() && (e.target as HTMLElement).matches(":focus-visible")) later(p, e.currentTarget);
    },
    onBlur: hide,
  });
  /** For the row's own button: the card describes it while shown. */
  const describedBy = (p: Listed) => (shown?.p.place_id === p.place_id ? PREVIEW_ID : undefined);

  return { shown, rowProps, describedBy };
}
