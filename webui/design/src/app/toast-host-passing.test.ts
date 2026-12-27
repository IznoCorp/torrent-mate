// A message about the screen it was said on leaves when a layer opens over that screen (preprod reading).
//
// WHAT MAKES THIS NON-VACUOUS. « Trié par A → Z. » followed the sheet opened right after and lay over
// its hero for the rest of its five seconds: the host moves every shown message to the top edge when a
// layer opens. The host is driven as the frame drives it — a message shown, then a layer published —
// and what it would draw is read back.
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.stubGlobal("window", {
  setTimeout: () => 1,
  clearTimeout: () => undefined,
  requestAnimationFrame: () => 1,
  performance: { now: () => 0 },
});

// THE FRAME'S OWN MEASUREMENT of a screen's bar is not under test: a document holding no message box.
vi.stubGlobal("document", {
  getElementById: () => null,
  documentElement: { style: { getPropertyValue: () => "0px", setProperty: () => undefined } },
});

// THE STORE AS THE HOST READS IT: where the reader is, and who hears a write.
const reader = { state: { page: "lib", libLens: "med" } as Record<string, unknown>, heard: [] as (() => void)[] };
/** Writes where the reader is, as a tab tapped does. */
function goes(patch: Record<string, unknown>): void {
  Object.assign(reader.state, patch);
  for (const listener of reader.heard) listener();
}
vi.mock("../lib/store-access", () => ({
  store: {
    read: () => ({ state: reader.state }),
    store: { subscribe: (listener: () => void) => (reader.heard.push(listener), { unsubscribe: () => undefined }) },
  },
}));

const { readMessage, showMessage, installToastHost } = await import("./toast-host");
const { setLayerOpen } = await import("./layer-presence");

installToastHost();
// A layer that is not a screen: it has no bar of its own to measure.
const SHEET = { matches: () => false, querySelector: () => null } as unknown as Element;

describe("a message and a layer opened over it", () => {
  beforeEach(() => setLayerOpen(null));

  it("takes a passing message off screen", () => {
    showMessage({ message: "sorted", passing: true });

    setLayerOpen(SHEET);

    expect(readMessage().shown).toBe(false);
  });

  it("keeps any other message, moved to the top edge", () => {
    showMessage({ message: "deleted" });

    setLayerOpen(SHEET);

    expect(readMessage()).toMatchObject({ shown: true, edge: "top" });
  });

  it("shows a passing message said while a layer is already open", () => {
    setLayerOpen(SHEET);

    showMessage({ message: "sorted", passing: true });

    expect(readMessage()).toMatchObject({ shown: true, edge: "top" });
  });
});

describe("a message and the reader gone elsewhere", () => {
  beforeEach(() => {
    setLayerOpen(null);
    goes({ page: "lib", libLens: "med", version: 0 });
  });

  it.each([["another lens", { libLens: "inc" }], ["another page", { page: "acq" }]])("takes a passing message off on %s", (_where, patch) => {
    showMessage({ message: "sorted", passing: true });

    goes({ version: 1 });
    expect(readMessage().shown).toBe(true);
    goes(patch);

    expect(readMessage().shown).toBe(false);
  });

  it("shows a message on a page the addresses do not know, and still follows the reader off it", () => {
    goes({ page: "nowhere" });
    showMessage({ message: "sorted", passing: true });
    expect(readMessage().shown).toBe(true);

    goes({ page: "lib" });

    expect(readMessage().shown).toBe(false);
  });

  it("keeps any other message: an outcome is read wherever the reader goes", () => {
    showMessage({ message: "deleted" });

    goes({ page: "acq" });

    expect(readMessage().shown).toBe(true);
  });
});
