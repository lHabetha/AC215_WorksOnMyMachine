import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createPeek, PEEK_GRACE_MS } from "./usePeek";

describe("createPeek", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());
  const setup = (held = () => false) => {
    const show = vi.fn();
    return { show, p: createPeek(show, held) };
  };

  it("opens at once and closes after the grace", () => {
    const { show, p } = setup();
    p.enter();
    expect(show).toHaveBeenLastCalledWith(true);
    p.leave();
    vi.advanceTimersByTime(PEEK_GRACE_MS - 1);
    expect(show).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(1);
    expect(show).toHaveBeenLastCalledWith(false);
  });

  it("stays open going from the rail to the panel", () => {
    const { show, p } = setup();
    p.enter();
    p.leave();
    vi.advanceTimersByTime(100);
    p.enter();
    vi.advanceTimersByTime(1000);
    expect(show).not.toHaveBeenCalledWith(false);
  });

  it("stays open while the keyboard is inside, and closes when focus leaves", () => {
    let held = true;
    const { show, p } = setup(() => held);
    p.enter();
    p.leave();
    vi.advanceTimersByTime(1000);
    expect(show).not.toHaveBeenCalledWith(false);
    held = false;
    p.blur();
    vi.advanceTimersByTime(PEEK_GRACE_MS);
    expect(show).toHaveBeenLastCalledWith(false);
  });

  it("a blur does not close it while the pointer is inside", () => {
    const { show, p } = setup();
    p.enter();
    p.blur();
    vi.advanceTimersByTime(1000);
    expect(show).not.toHaveBeenCalledWith(false);
  });
});
