// Retour from a sheet opened from a panel brings the list back where it was.
//
// WHAT MAKES THIS NON-VACUOUS. The history is the router's own and the entries are written as the interface writes
// them: a panel pushes its layer over the page, « Voir la fiche » leaves a screen on that layer's entry, and Retour
// lands on the layer. The page's viewport is a stand-in whose content is drawn again at its top. Without the page
// behind a layer being remembered, the list came back at 0 where it had been left 361 px down (BUGS.md, 2026-12-27).
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  port: { id: "port", scrollTop: 0, querySelectorAll: () => [] as unknown[], getBoundingClientRect: () => ({ top: 0, bottom: 800 }) },
  frames: [] as (() => void)[],
  hands: new Map<string, () => void>(),
}));

vi.stubGlobal("document", { querySelector: () => null, getElementById: () => world.port });
vi.stubGlobal("requestAnimationFrame", (frame: () => void) => world.frames.push(frame));
vi.stubGlobal("addEventListener", (hand: string, heard: () => void) => world.hands.set(hand, heard));
vi.stubGlobal("removeEventListener", () => undefined);
vi.mock("./history-bridge", async () => {
  const { createMemoryHistory } = await import("@tanstack/react-router");
  return { history: createMemoryHistory({ initialEntries: ["/media"] }) };
});
vi.mock("./page-switch", () => ({ walk: { passOverEntry: () => undefined } }));

const { history: entries } = await import("./history-bridge");
const { walk } = await import("./page-switch");
const { installScrollRestoration } = await import("./scroll-restoration");
installScrollRestoration();

/** Plays the frames asked for, those they ask for in turn included. */
function draw(): void {
  while (world.frames.length > 0) world.frames.shift()!();
}

const layer = { layer: "panel" } as never;

beforeEach(() => {
  entries.push("/add");
  draw();
  world.port.scrollTop = 0;
});

describe("the reader's hand", () => {
  it("wins over the place being put back", () => {
    world.port.scrollTop = 361;
    entries.push("/media/tmdb/2002");
    world.port.scrollTop = 0;
    entries.back();
    world.hands.get("wheel")?.();
    world.port.scrollTop = 40;
    draw();
    expect(world.port.scrollTop).toBe(40);
  });
});

describe("a list left from its panel", () => {
  it("comes back where it was, the sheet stacked on the panel's entry", () => {
    world.port.scrollTop = 361;
    entries.push("/add?panel=result", layer);
    entries.push("/media/tmdb/2002");
    world.port.scrollTop = 0;
    entries.back();
    draw();
    expect(world.port.scrollTop).toBe(361);
  });

  it("comes back where it was, the sheet in the place of the panel's entry", () => {
    world.port.scrollTop = 361;
    entries.push("/add?panel=result", layer);
    entries.replace("/media/tmdb/2002");
    world.port.scrollTop = 0;
    entries.back();
    draw();
    expect(world.port.scrollTop).toBe(361);
  });

  it("and stays there when the panel put back is closed at once", () => {
    world.port.scrollTop = 361;
    entries.push("/add?panel=result", layer);
    entries.push("/media/tmdb/2002");
    world.port.scrollTop = 0;
    entries.back();
    entries.back();
    draw();
    expect(world.port.scrollTop).toBe(361);
  });
});

describe("a panel opened and closed over the list", () => {
  it("leaves the list where the reader scrolled it to meanwhile", () => {
    world.port.scrollTop = 100;
    entries.push("/add?panel=result", layer);
    world.port.scrollTop = 250;
    entries.back();
    draw();
    expect(world.port.scrollTop).toBe(250);
  });
});

// PLAYED: Réglages with a change unsaved, Retour, « Rester », then « Abandonner »: the library came back where Réglages
// had been scrolled.
describe("a step back the unsaved changes hold", () => {
  it("keeps the page where it was, and the one below where IT was", () => {
    world.port.scrollTop = 420;
    entries.push("/settings");
    world.port.scrollTop = 150;

    entries.back();
    walk.passOverEntry();
    // THE PAGE KEPT IS STILL THE ONE DRAWN: the one below must not scroll it.
    draw();
    expect(world.port.scrollTop).toBe(150);
    entries.forward();
    draw();
    expect(world.port.scrollTop).toBe(150);

    entries.back();
    world.port.scrollTop = 0;
    draw();
    expect(world.port.scrollTop).toBe(420);
  });
});

describe("an address seen before, reached forward", () => {
  it("starts at its top: only a return restores", () => {
    world.port.scrollTop = 361;
    entries.push("/media/tmdb/2002");
    world.port.scrollTop = 0;
    entries.push("/add");
    draw();
    expect(world.port.scrollTop).toBe(0);
  });
});
