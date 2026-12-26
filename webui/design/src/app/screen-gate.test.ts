// A screen opened by its address is held to the right of the page it hangs under.
//
// WHAT MAKES THIS NON-VACUOUS. The ranking and the global quality profile drew themselves to an account without
// the settings right, and reported the 403 of their reads as a failed read (journeys of 2026-12-25, a guest).
// The decision is read for a guest's rights and for an administrator's.
import { describe, expect, it, vi } from "vitest";

// THE NAVIGATION TABLE LOADS EVERY PAGE, and one of them wires a `resize` listener as it loads.
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

const { screenOpens } = await import("./screen-gate");

/** The rights of an account holding the rights named. */
const rights = (...held: string[]) => ({
  known: true, forbidden: [],
  holds: (right: string) => held.includes(right),
  holdsAny: (asked: readonly string[]) => asked.some((right) => held.includes(right)),
}) as never;

describe("a screen of the settings page", () => {
  it("is closed to an account without the right the page asks", () => {
    expect(screenOpens("cfg", rights("library.read"))).toBe(false);
  });

  it("opens to an account that holds it", () => {
    expect(screenOpens("cfg", rights("configuration.view"))).toBe(true);
  });
});

describe("a screen of the acquisition page", () => {
  it("is closed to an account that only reads the library", () => {
    expect(screenOpens("acq", rights("library.read"))).toBe(false);
  });

  it("opens to a requester", () => {
    expect(screenOpens("acq", rights("acquisition.request"))).toBe(true);
  });
});
