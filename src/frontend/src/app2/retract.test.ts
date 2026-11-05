import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HOVER_MS, Retract, RETRACT_MS } from "./retract";

let changes: boolean[];
let r: Retract;
beforeEach(() => {
  vi.useFakeTimers();
  changes = [];
  r = new Retract((o) => changes.push(o));
});
afterEach(() => {
  r.dispose();
  vi.useRealTimers();
});

describe("Retract (the year slider's open and close)", () => {
  it("a tap opens it at once and it folds 3 s after", () => {
    r.expand();
    expect(r.open).toBe(true);
    vi.advanceTimersByTime(RETRACT_MS - 1);
    expect(r.open).toBe(true);
    vi.advanceTimersByTime(1);
    expect(r.open).toBe(false);
    expect(changes).toEqual([true, false]);
  });

  it("each interaction starts the 3 s again", () => {
    r.expand();
    vi.advanceTimersByTime(2500);
    r.poke(); // the thumb moved
    vi.advanceTimersByTime(2500);
    expect(r.open).toBe(true);
    vi.advanceTimersByTime(500);
    expect(r.open).toBe(false);
  });

  it("stays open while a finger drags, and counts down from when it lets go", () => {
    r.hold("drag");
    r.expand();
    vi.advanceTimersByTime(10_000);
    expect(r.open).toBe(true);
    r.release("drag");
    vi.advanceTimersByTime(RETRACT_MS);
    expect(r.open).toBe(false);
  });

  it("opens on hover after a short pause, stays while the mouse rests, folds 3 s after it leaves", () => {
    r.hoverIn();
    expect(r.open).toBe(false);
    vi.advanceTimersByTime(HOVER_MS);
    expect(r.open).toBe(true);
    vi.advanceTimersByTime(60_000);
    expect(r.open).toBe(true);
    r.hoverOut();
    vi.advanceTimersByTime(RETRACT_MS - 1);
    expect(r.open).toBe(true);
    vi.advanceTimersByTime(1);
    expect(r.open).toBe(false);
  });

  it("a mouse passing over does not open it", () => {
    r.hoverIn();
    vi.advanceTimersByTime(HOVER_MS - 10);
    r.hoverOut();
    vi.advanceTimersByTime(10_000);
    expect(changes).toEqual([]);
  });

  it("Escape folds it at once; releasing a hold that is not held does nothing", () => {
    r.expand();
    r.collapse();
    expect(r.open).toBe(false);
    r.release("hover");
    vi.advanceTimersByTime(10_000);
    expect(changes).toEqual([true, false]);
  });

  it("stays open while the keyboard focus is inside, even after the mouse leaves", () => {
    r.hoverIn();
    vi.advanceTimersByTime(HOVER_MS);
    r.hold("focus");
    r.hoverOut();
    vi.advanceTimersByTime(10_000);
    expect(r.open).toBe(true);
    r.release("focus"); // tabbed out
    vi.advanceTimersByTime(RETRACT_MS);
    expect(r.open).toBe(false);
  });
});
