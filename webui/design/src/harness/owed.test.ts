// An owed act is its state's: leaving the state drops it (row 768). An act that outlived its state ran over
// whichever state the walk had reached, and a journey it asked for read a world that served no such seed.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const leaving = vi.hoisted(() => ({ stops: [] as (() => void)[] }));
vi.mock("./drive", () => ({ onLeave: (stop: () => void) => void leaving.stops.push(stop) }));
// The page's `window` is the global here: its timers are the ones the fake clock drives.
vi.stubGlobal("window", globalThis);

vi.stubGlobal("requestAnimationFrame", (frame: () => void) => setTimeout(frame, 16));

const { owed, owedOnceDrawn } = await import("./owed");

/** Leaves the state, the way `__go` does before it drives the next one. */
function leave(): void {
  const stops = leaving.stops;
  leaving.stops = [];
  for (const stop of stops) stop();
}

/** The count the readers wait on. */
function owedActs(): number {
  return (window as unknown as { __owedActs: number }).__owedActs;
}

describe("an act a named state owes", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    leaving.stops = [];
    vi.useRealTimers();
  });

  it("runs after its delay while its state stands", () => {
    const act = vi.fn();
    owed(act, 400);
    expect(owedActs()).toBe(1);
    vi.advanceTimersByTime(400);
    expect(act).toHaveBeenCalledOnce();
    expect(owedActs()).toBe(0);
  });

  it("produces nothing in the next state once its own state is left", () => {
    // A state's journey, asked 400 ms after its drive — `acq-superseded-pack-keeps-newer`'s `after`.
    const produce = vi.fn();
    owed(() => produce("ladder", "wanted-of-the-left-state"), 400);
    leave();
    // The next state stands while the delay runs out.
    vi.advanceTimersByTime(400);
    expect(produce).not.toHaveBeenCalled();
    expect(owedActs()).toBe(0);
  });

  it("is owed from the ask until what it taps is drawn, tapped, and its transition under way", () => {
    let drawn = false;
    const tap = vi.fn();
    owedOnceDrawn(() => { if (drawn) tap(); return drawn; }, 3000);
    vi.advanceTimersByTime(500);
    expect([owedActs(), tap.mock.calls.length]).toEqual([1, 0]);
    drawn = true;
    vi.advanceTimersByTime(16);
    expect([owedActs(), tap.mock.calls.length]).toEqual([1, 1]);
    vi.advanceTimersByTime(200);
    expect([owedActs(), tap.mock.calls.length]).toEqual([0, 1]);
  });

  it("is given up at its limit, and never tapped once its state is left", () => {
    const attempt = vi.fn(() => false);
    owedOnceDrawn(attempt, 100);
    vi.advanceTimersByTime(200);
    expect(owedActs()).toBe(0);
    owedOnceDrawn(attempt, 3000);
    leave();
    attempt.mockClear();
    vi.advanceTimersByTime(3000);
    expect([owedActs(), attempt.mock.calls.length]).toEqual([0, 0]);
  });
});
