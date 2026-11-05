// When the map's year slider (YearSlider.tsx) is open: it opens on hover (desktop, after a short pause so a pointer
// passing over does not open it) or a tap (phones), and closes RETRACT_MS after the last interaction. It stays open
// while a mouse rests on it, a finger or button drags its thumb or the keyboard focus is inside it; the countdown
// starts when that ends. Pure timer logic, so it is unit-tested with fake timers.

export const RETRACT_MS = 3000;
export const HOVER_MS = 120;

export type Hold = "hover" | "drag" | "focus";

export class Retract {
  open = false;
  private holds = new Set<Hold>();
  private retractTimer: ReturnType<typeof setTimeout> | null = null;
  private hoverTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly onChange: (open: boolean) => void,
    private readonly ms = RETRACT_MS,
    private readonly hoverMs = HOVER_MS,
  ) {}

  /** Open now (a tap, a click, the keyboard) and count down from now. */
  expand() {
    this.clearHover();
    this.set(true);
    this.poke();
  }

  /** Any interaction while open (the thumb moved, a key): the countdown starts again. */
  poke() {
    this.clearRetract();
    if (this.open && !this.holds.size) this.retractTimer = setTimeout(() => this.collapse(), this.ms);
  }

  /** A mouse came over it: open after a short pause, and stay open while it rests there. */
  hoverIn() {
    this.hold("hover");
    if (this.open || this.hoverTimer) return;
    this.hoverTimer = setTimeout(() => {
      this.hoverTimer = null;
      this.set(true);
    }, this.hoverMs);
  }

  /** The mouse left: no opening if it only passed by, otherwise the countdown starts. */
  hoverOut() {
    this.clearHover();
    this.release("hover");
  }

  hold(h: Hold) {
    this.holds.add(h);
    this.clearRetract();
  }

  release(h: Hold) {
    if (!this.holds.delete(h)) return;
    this.poke();
  }

  /** Close now (Escape, or the countdown ran out). */
  collapse() {
    this.clearRetract();
    this.clearHover();
    this.holds.clear();
    this.set(false);
  }

  dispose() {
    this.clearRetract();
    this.clearHover();
  }

  private set(open: boolean) {
    if (open === this.open) return;
    this.open = open;
    this.onChange(open);
  }
  private clearRetract() {
    if (this.retractTimer) clearTimeout(this.retractTimer);
    this.retractTimer = null;
  }
  private clearHover() {
    if (this.hoverTimer) clearTimeout(this.hoverTimer);
    this.hoverTimer = null;
  }
}
