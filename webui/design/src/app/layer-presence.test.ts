// Where a message stands on an open screen: below the screen's bar, and below what the screen says a message
// must not cover.
//
// WHAT THIS HOLDS. On the add screen the « ajouté à votre liste » message stood right under the bar: over the
// search field and the top of the type switch, until dismissed (film journey of 2026-12-26). The screen now marks
// its form `data-message-below`, and the published offset reaches under it.
import { afterEach, describe, expect, it, vi } from "vitest";
import { setLayerOpen } from "./layer-presence";

afterEach(() => {
  setLayerOpen(null);
  vi.unstubAllGlobals();
});

/**
 * A document whose message box starts at the frame's top, recording what is written on its root.
 *
 * @param frameHeight The frame's height, in pixels.
 * @returns What was written on the document element.
 */
function documentOf(frameHeight: number): Record<string, string> {
  const written: Record<string, string> = {};
  vi.stubGlobal("document", {
    getElementById: () => ({ offsetParent: { getBoundingClientRect: () => ({ top: 0, height: frameHeight }) } }),
    documentElement: {
      style: {
        getPropertyValue: (name: string) => written[name] ?? "",
        setProperty: (name: string, value: string) => { written[name] = value; },
      },
    },
  });
  return written;
}

/**
 * A screen layer holding a bar, and maybe a part a message stays below.
 *
 * @param barBottom Where the bar ends.
 * @param keptBottom Where the kept part ends, or null when the screen marks none.
 * @returns The layer.
 */
function screenWith(barBottom: number, keptBottom: number | null): Element {
  const box = (bottom: number) => ({ getBoundingClientRect: () => ({ bottom }) });
  return {
    matches: (selector: string) => selector === '[data-part="screen"]',
    querySelector: (selector: string) =>
      selector === '[data-part="screen/bar"]' ? box(barBottom)
        : selector === "[data-message-below]" && keptBottom !== null ? box(keptBottom) : null,
  } as unknown as Element;
}

describe("the offset a message is placed from on an open screen", () => {
  it("is the bar's foot on a screen that marks nothing", () => {
    const written = documentOf(844);
    setLayerOpen(screenWith(52, null));
    expect(written["--tm-screen-bar-bottom"]).toBe("52px");
  });

  it("reaches under the part the screen keeps clear: the add screen's search field and type switch", () => {
    const written = documentOf(844);
    setLayerOpen(screenWith(52, 168));
    expect(written["--tm-screen-bar-bottom"]).toBe("168px");
  });

  it("stays at the bar's foot when the kept part is scrolled away or reaches past half the frame", () => {
    const written = documentOf(844);
    setLayerOpen(screenWith(52, -40));
    expect(written["--tm-screen-bar-bottom"]).toBe("52px");
    setLayerOpen(screenWith(52, 600));
    expect(written["--tm-screen-bar-bottom"]).toBe("52px");
  });
});
