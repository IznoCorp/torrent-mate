// Where a message stands on an open screen: below the screen's bar, and below what the screen says a message
// must not cover.
//
// WHAT THIS HOLDS. On the add screen the « ajouté à votre liste » message stood right under the bar: over the
// search field and the top of the type switch, until dismissed (film journey of 2026-12-26). The screen now marks
// its form `data-message-below`, and the published offset reaches under it.
//
// AND IT FOLLOWS THE FORM. The form scrolls with the results and grows with what is typed: measured once when the
// screen opened, a message shown after the list was scrolled stood at the form's former foot, in the middle of
// the results. The offset is read again when anything in the screen scrolls and when the kept part changes size.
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
  return movingScreen(barBottom, keptBottom).layer;
}

/** A screen whose kept part moves, with what listens to its scrolls and what is watched for a change of size. */
interface MovingScreen {
  layer: Element;
  /** The kept part, as the layer answers it. */
  kept: object;
  /** Moves the kept part's foot. */
  moveKept: (bottom: number) => void;
  /** Tells the layer something scrolled inside it. */
  scroll: () => void;
  /** How many scroll listeners the layer holds. */
  listening: () => number;
}

/**
 * A screen layer whose kept part can move, as a form scrolling with its list does.
 *
 * @param barBottom Where the bar ends.
 * @param keptBottom Where the kept part ends at first, or null when the screen marks none.
 * @returns The layer and the hands on it.
 */
function movingScreen(barBottom: number, keptBottom: number | null): MovingScreen {
  let foot = keptBottom ?? 0;
  const bar = { getBoundingClientRect: () => ({ bottom: barBottom }) };
  const kept = { getBoundingClientRect: () => ({ bottom: foot }) };
  const scrolls = new Set<() => void>();
  const layer = {
    matches: (selector: string) => selector === '[data-part="screen"]',
    querySelector: (selector: string) =>
      selector === '[data-part="screen/bar"]' ? bar : selector === "[data-message-below]" && keptBottom !== null ? kept : null,
    addEventListener: (type: string, listener: () => void) => { if (type === "scroll") scrolls.add(listener); },
    removeEventListener: (type: string, listener: () => void) => { if (type === "scroll") scrolls.delete(listener); },
  } as unknown as Element;
  return {
    layer,
    kept,
    moveKept: (bottom) => { foot = bottom; },
    scroll: () => { for (const listener of [...scrolls]) listener(); },
    listening: () => scrolls.size,
  };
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

  it("follows the kept part as the screen scrolls: a form scrolled away leaves the message at the bar's foot", () => {
    const written = documentOf(844);
    const screen = movingScreen(52, 168);
    setLayerOpen(screen.layer);
    expect(written["--tm-screen-bar-bottom"]).toBe("168px");

    screen.moveKept(120);
    screen.scroll();
    expect(written["--tm-screen-bar-bottom"]).toBe("120px");

    screen.moveKept(-40);
    screen.scroll();
    expect(written["--tm-screen-bar-bottom"]).toBe("52px");
  });

  it("stops listening to a screen that is no longer on top", () => {
    const written = documentOf(844);
    const screen = movingScreen(52, 168);
    setLayerOpen(screen.layer);
    setLayerOpen(screenWith(60, null));

    expect(screen.listening()).toBe(0);
    screen.moveKept(300);
    screen.scroll();
    expect(written["--tm-screen-bar-bottom"]).toBe("60px");
  });

  it("reads the offset again when the kept part changes size", () => {
    const watched: object[] = [];
    let resized: () => void = () => undefined;
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: () => void) { resized = callback; }
      observe(target: object): void { watched.push(target); }
      disconnect(): void { watched.length = 0; }
    });
    const written = documentOf(844);
    const screen = movingScreen(52, 168);
    setLayerOpen(screen.layer);
    expect(watched).toContain(screen.kept);

    screen.moveKept(212);
    resized();
    expect(written["--tm-screen-bar-bottom"]).toBe("212px");
  });
});
