// Every role lands on a page it opens.
//
// WHAT MAKES THIS NON-VACUOUS. The bare address and a sign-in stand on Acquisition before the account is read: a guest
// holding `library.read` alone read « this address leads nowhere » at each (dev, 2026-12-26). The page moved to is
// asked for each role's rights, and an address somebody typed is never moved — but « this account opens no page »,
// which said it to an account that opens some.
import { describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

// THE FRAME'S VERBS LOAD EVERY SURFACE, and the landing is not what is read here.
vi.mock("./frame-verbs", () => ({ landSignedIn: () => undefined }));

const { movedFromHome } = await import("./entry-page");

/** The rights of an account holding the rights named. */
const rights = (known: boolean, ...held: string[]) => ({
  known, forbidden: [],
  holds: (right: string) => held.includes(right),
  holdsAny: (asked: readonly string[]) => asked.some((right) => held.includes(right)),
}) as never;

describe("the page an account lands on", () => {
  it("is the library for a guest, from the bare address and after the gate", () => {
    expect(movedFromHome(rights(true, "library.read"), "acq", "/acquisition")).toBe("lib");
  });

  it("is Acquisition for a role that opens it", () => {
    expect(movedFromHome(rights(true, "library.read", "acquisition.request"), "acq", "/acquisition")).toBeUndefined();
  });

  it("is decided by nobody before the account is read", () => {
    expect(movedFromHome(rights(false), "acq", "/acquisition")).toBeUndefined();
  });

  it("is never the page that says it opens none, for an account that opens one", () => {
    expect(movedFromHome(rights(true, "library.read"), "no-access", "/no-access")).toBe("lib");
    expect(movedFromHome(rights(true, "acquisition.request"), "no-access", "/no-access")).toBe("acq");
  });

  it("stays the page that says it opens none for an account that opens none, and before it is read", () => {
    expect(movedFromHome(rights(true), "no-access", "/no-access")).toBeUndefined();
    expect(movedFromHome(rights(false), "no-access", "/no-access")).toBeUndefined();
  });

  it("leaves another page, and a screen over the home page, where they are", () => {
    expect(movedFromHome(rights(true, "library.read"), "cfg", "/settings")).toBeUndefined();
    expect(movedFromHome(rights(true, "library.read"), "acq", "/add")).toBeUndefined();
  });
});
