// A standing message — an act taken, in progress — stays until its outcome replaces it.
//
// WHAT MAKES THIS NON-VACUOUS. Every message left after five seconds: a deletion that takes ten was said in
// progress for five, then the screen said nothing until the answer — « comme si c'était rien passé » (the
// operator, preprod, 2026-12-26). The host's clock is a recorder here: a standing message starts none, any other
// message starts its own, and the outcome said over a standing message gets the few seconds every outcome has.
import { beforeEach, describe, expect, it, vi } from "vitest";

const clock = vi.hoisted(() => ({ started: [] as number[] }));

vi.stubGlobal("window", {
  setTimeout: (_run: () => void, duration: number) => {
    clock.started.push(duration);
    return 1;
  },
  clearTimeout: () => undefined,
  requestAnimationFrame: () => 1,
  performance: { now: () => 0 },
});
vi.stubGlobal("document", {
  getElementById: () => null,
  documentElement: { style: { getPropertyValue: () => "0px", setProperty: () => undefined } },
});

const { readMessage, showMessage, hideMessage, installToastHost } = await import("./toast-host");

installToastHost();

describe("a standing message", () => {
  beforeEach(() => {
    hideMessage();
    clock.started.length = 0;
  });

  it("starts no clock: it stays on screen", () => {
    showMessage({ message: "deleting", standing: true });

    expect(readMessage()).toMatchObject({ shown: true, message: { message: "deleting" } });
    expect(clock.started).toEqual([]);
  });

  it("is replaced by the outcome, which leaves after its own few seconds", () => {
    showMessage({ message: "deleting", standing: true });

    showMessage({ message: "deleted" });

    expect(readMessage()).toMatchObject({ shown: true, message: { message: "deleted" } });
    expect(clock.started).toEqual([5000]);
  });
});
