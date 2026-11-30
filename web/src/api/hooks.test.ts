import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { poll } from "./hooks";

/** A stand-in for document: hidden or not, and its visibilitychange listeners. */
function fakeDoc(hidden = false) {
  const listeners = new Set<() => void>();
  return {
    hidden,
    addEventListener: (_: string, f: () => void) => listeners.add(f),
    removeEventListener: (_: string, f: () => void) => listeners.delete(f),
    set(h: boolean) {
      this.hidden = h;
      listeners.forEach((f) => f());
    },
    listeners,
  };
}

describe("poll: refresh only while the tab is visible", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("ticks every interval while visible, not at all while hidden", () => {
    const doc = fakeDoc();
    const tick = vi.fn();
    poll(60, tick, doc as unknown as Document);
    vi.advanceTimersByTime(180_000);
    expect(tick).toHaveBeenCalledTimes(3);
    doc.set(true);
    vi.advanceTimersByTime(3_600_000);
    expect(tick).toHaveBeenCalledTimes(3);
  });

  it("coming back after a full interval ticks at once; after a short switch it waits for the next tick", () => {
    const doc = fakeDoc();
    const tick = vi.fn();
    poll(60, tick, doc as unknown as Document);
    doc.set(true);
    vi.advanceTimersByTime(10_000);
    doc.set(false); // back after 10 s: data still fresh
    expect(tick).toHaveBeenCalledTimes(0);
    vi.advanceTimersByTime(60_000);
    expect(tick).toHaveBeenCalledTimes(1);
    doc.set(true);
    vi.advanceTimersByTime(600_000);
    doc.set(false); // back after 10 min: refresh now
    expect(tick).toHaveBeenCalledTimes(2);
  });

  it("a tab opened in the background starts polling only once shown; stopping removes the listener", () => {
    const doc = fakeDoc(true);
    const tick = vi.fn();
    const stop = poll(60, tick, doc as unknown as Document);
    vi.advanceTimersByTime(300_000);
    expect(tick).toHaveBeenCalledTimes(0);
    doc.set(false);
    expect(tick).toHaveBeenCalledTimes(1);
    stop();
    expect(doc.listeners.size).toBe(0);
    vi.advanceTimersByTime(300_000);
    expect(tick).toHaveBeenCalledTimes(1);
  });
});
