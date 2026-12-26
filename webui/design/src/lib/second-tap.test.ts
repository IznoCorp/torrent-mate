// The second tap of a double tap never reaches what the first uncovered.
//
// WHAT MAKES THIS NON-VACUOUS. The listener is installed over a window whose clicks the test sends: a confirmation
// closed by a first tap, then a second at the same point — which opened the role's panel under it (dev, 2026-12-26).
// The same second tap later, or elsewhere, is another intention and must pass.
import { beforeEach, describe, expect, it, vi } from "vitest";

const heard = vi.hoisted(() => {
  const held = { listener: undefined as ((event: never) => void) | undefined };
  vi.stubGlobal("window", { addEventListener: (_name: string, listener: never) => { held.listener = listener; } });
  return held;
});

const { closedByTap, installSecondTap } = await import("./second-tap");

/** Sends one tap, and says whether it was dropped before anything answered it. */
function tap(at: number, x = 200, y = 600, more: object = {}): boolean {
  const stop = vi.fn();
  heard.listener!({
    isTrusted: true, detail: 1, clientX: x, clientY: y, timeStamp: at, preventDefault: () => undefined,
    stopImmediatePropagation: stop, ...more,
  } as never);
  return stop.mock.calls.length > 0;
}

beforeEach(() => {
  installSecondTap();
  tap(0, 1, 1);
});

describe("a tap after one that closed a confirmation", () => {
  it("is dropped at once at the same place", () => {
    tap(10_000);
    closedByTap();
    expect(tap(10_150)).toBe(true);
  });

  it("is heard later, or elsewhere", () => {
    tap(20_000);
    closedByTap();
    expect(tap(21_000)).toBe(false);
    tap(30_000);
    closedByTap();
    expect(tap(30_150, 200, 400)).toBe(false);
  });

  it("is heard when it closed nothing", () => {
    tap(40_000);
    expect(tap(40_150)).toBe(false);
  });

  it("is never a keyboard's or a program's click", () => {
    tap(50_000);
    closedByTap();
    expect(tap(50_150, 200, 600, { detail: 0 })).toBe(false);
  });
});
