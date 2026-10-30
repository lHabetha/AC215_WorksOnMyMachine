// Hover-to-peek on the folded results rail: the pointer on the rail opens the results as an overlay over the map (the
// saved layout and the map stay as they are); it folds again 200 ms after the pointer has left the rail and the panel,
// unless the keyboard is working inside it. Pointer devices only.
import { useEffect, useMemo, useState, type PointerEvent } from "react";
import { canHover } from "./preview";

export const PEEK_GRACE_MS = 200;

/** The peek's timing, without React or the DOM. `held` says the keyboard is inside, so it must stay open. */
export function createPeek(show: (open: boolean) => void, held: () => boolean, graceMs = PEEK_GRACE_MS) {
  let inside = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  const cancel = () => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  };
  const later = () => {
    cancel();
    timer = setTimeout(() => {
      timer = null;
      if (!inside && !held()) show(false);
    }, graceMs);
  };
  return {
    enter() {
      inside = true;
      cancel();
      show(true);
    },
    leave() {
      inside = false;
      later();
    },
    /** Focus left something inside: it may have been all that kept the panel open. */
    blur: () => {
      if (!inside) later();
    },
    stop() {
      inside = false;
      cancel();
      show(false);
    },
  };
}

export function usePeek(enabled: boolean) {
  const [open, setOpen] = useState(false);
  const peek = useMemo(
    // A mouse click leaves focus on a row without being :focus-visible, so it does not hold the panel open.
    () => createPeek(setOpen, () => !!document.querySelector(".pane.results.peek :focus-visible")),
    [],
  );
  useEffect(() => {
    if (!enabled) peek.stop();
  }, [enabled, peek]);
  useEffect(() => () => peek.stop(), [peek]);

  const hover = {
    onPointerEnter: (e: PointerEvent<HTMLElement>) => {
      if (e.pointerType !== "touch" && canHover()) peek.enter();
    },
    onPointerLeave: (e: PointerEvent<HTMLElement>) => {
      if (e.pointerType !== "touch") peek.leave();
    },
  };
  return { open: open && enabled, hover, blur: peek.blur, stop: peek.stop };
}
