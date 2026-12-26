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
