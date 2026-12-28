// A tap the guard refuses leaves no sign of having been taken: the pressed state is not drawn for it.
//
// WHAT MAKES THIS NON-VACUOUS. The guard is installed on a stand-in window and told its events in the order a browser
// sends them. « Retirer de la liste » dimmed under a tap refused while its panel was sliding, and no request left
// (BUGS.md, 2026-12-26). The mark the stylesheet reads is asked for each tap, the taken and the refused; what
// is drawn needs a browser.
import { beforeEach, describe, expect, it, vi } from "vitest";

const world = vi.hoisted(() => ({
  now: 10_000, marks: new Set<string>(), hears: new Map<string, ((event: unknown) => void)[]>(),
  state: { panelOpen: false } as Record<string, unknown>, changed: () => undefined as void,
}));

vi.stubGlobal("performance", { now: () => world.now });
vi.stubGlobal("window", {
  setInterval: () => 0, clearInterval: () => undefined, location: { pathname: "/" },
  addEventListener: (name: string, hear: (event: unknown) => void) =>
    void world.hears.set(name, [...(world.hears.get(name) ?? []), hear]),
});
vi.stubGlobal("document", {
  elementFromPoint: () => null,
  documentElement: { toggleAttribute: (name: string, on: boolean) => void (on ? world.marks.add(name) : world.marks.delete(name)) },
});

const { installTapGuard } = await import("./tap-guard");
installTapGuard(() => world.state, (changed) => void (world.changed = changed), () => undefined);

/** Sends one event to the window, and says whether it was refused. */
function send(name: string, event: Record<string, unknown> = {}): boolean {
  let refused = false;
  for (const hear of world.hears.get(name) ?? []) {
    hear({ preventDefault: () => void (refused = true), stopImmediatePropagation: () => undefined, ...event });
  }
  return refused;
}

/** A finger lands. */
const land = () => send("pointerdown", { isPrimary: true, button: 0, pointerType: "touch", width: 20, height: 20, clientX: 200, clientY: 700 });
/** It lifts: whether the click was refused. */
const lift = () => {
  send("pointerup");
  return send("click", { detail: 1 });
};
const refusedShown = () => world.marks.has("data-tap-refused");

/** The panel opens: it slides for 450 ms. */
function openPanel(): void {
  world.state = { panelOpen: true };
  world.changed();
}

beforeEach(() => {
  world.state = { panelOpen: false };
  world.changed();
  world.now += 10_000;
  world.marks.clear();
});

describe("the pressed state of a tap", () => {
  it("is worn by a tap that acts", () => {
    land();
    expect(refusedShown()).toBe(false);
    expect(lift()).toBe(false);
  });

  it("is not worn by a tap refused while the panel slides, nor by the second one 200 ms later", () => {
    openPanel();
    world.now += 200;
    land();
    expect(refusedShown()).toBe(true);
    expect(lift()).toBe(true);
    // THE BROWSER DRAWS `:active` FOR A WHILE AFTER A TAP: the mark outlives the finger.
    expect(refusedShown()).toBe(true);
  });

  it("is worn again by the next tap that acts, and by a key", () => {
    openPanel();
    world.now += 200;
    land();
    lift();
    send("keydown");
    expect(refusedShown()).toBe(false);
    openPanel();
    world.now += 5_000;
    land();
    expect(refusedShown()).toBe(false);
    expect(lift()).toBe(false);
  });
});

// The page drawn again under a finger that is down: what the browser clicks is no longer what was pressed.
describe("a click that reaches another control than the one pressed", () => {
  /** A button of the page, standing at a height. */
  const button = (verb: string, y: number) => {
    const one = {
      tagName: "BUTTON", dataset: { [verb]: "x" }, parentElement: null, isConnected: true, y, clicks: 0,
      matches: (asked: string) => asked.includes("button"), closest: () => null,
      getAttribute: () => null, hasAttribute: () => false,
      getBoundingClientRect: () => ({ x: 0, y: one.y }), click: () => void (one.clicks += 1),
    };
    return one;
  };

  it("is given to the one pressed, and refused to the one that took its place", () => {
    const pressed = button("journeyYear", 700);
    const other = button("journeyRequeue", 750);
    send("pointerdown", { isPrimary: true, button: 0, pointerType: "touch", width: 20, height: 20, clientX: 200, clientY: 700, target: pressed });
    pressed.y = 750;
    other.y = 700;
    send("pointerup");
    expect(send("click", { detail: 1, target: other })).toBe(true);
    expect([pressed.clicks, other.clicks]).toEqual([1, 0]);
  });
});
