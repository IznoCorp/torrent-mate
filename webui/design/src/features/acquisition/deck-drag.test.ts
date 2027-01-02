// What a drag on a deck card leaves behind it. A mouse's drag ends on a click, and that click must not open the
// sheet of the card just thrown; a gesture the browser takes back (it scrolls the card's text) throws nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";

const thrown = vi.hoisted(() => vi.fn());
const press = vi.hoisted(() => ({ answered: false }));
vi.mock("../../lib/press-arbitration", async (original) => ({ ...(await original<object>()), pressAnswered: () => press.answered }));
const heard = vi.hoisted(() => {
  class Element_ {}
  const listeners: Record<string, ((event: unknown) => void)[]> = {};
  const add = (name: string, listener: (event: unknown) => void) => { (listeners[name] ??= []).push(listener); };
  vi.stubGlobal("HTMLElement", Element_);
  vi.stubGlobal("window", { addEventListener: add });
  return { Element_, listeners, add };
});
vi.mock("./discover-feed", () => ({
  dismissSug: vi.fn(), fillSug: vi.fn(), passSug: vi.fn(), redrawFeed: vi.fn(),
  sugFoot: vi.fn(), throwDeckCard: thrown,
}));

const { installDiscoverSwipe } = await import("./card-gestures");
installDiscoverSwipe({ addEventListener: heard.add } as unknown as HTMLElement);

const card = Object.assign(new heard.Element_(), {
  dataset: { deck: "0" }, isConnected: true,
  style: {} as Record<string, string>,
  classList: { add: () => undefined, remove: () => undefined },
  querySelector: () => null,
  querySelectorAll: () => [],
});
const tell = (name: string, event: unknown) => (heard.listeners[name] ?? []).forEach((listener) => listener(event));

/**
 * One gesture on the top card, then the click a mouse sends after it.
 *
 * @param across How far it travels to the side.
 * @param down How far down.
 * @param end What ends it.
 * @returns Whether the click was stopped.
 */
function gesture(across: number, down: number, end = "pointerup"): boolean {
  tell("pointerdown", { target: { closest: (selector: string) => (selector.includes("deck/card") ? card : null) }, isPrimary: true, clientX: 100, clientY: 100 });
  if (across !== 0 || down !== 0) tell("pointermove", { clientX: 100 + across, clientY: 100 + down });
  tell(end, {});
  const stop = vi.fn();
  tell("click", { detail: 1, preventDefault: vi.fn(), stopImmediatePropagation: stop });
  return stop.mock.calls.length > 0;
}

beforeEach(() => thrown.mockClear());

describe("the click after a drag on a deck card", () => {
  it("is stopped when the card was dragged to a side, thrown or brought back", () => {
    expect(gesture(160, 4)).toBe(true);
    expect(gesture(-160, 4)).toBe(true);
    expect(gesture(40, 2)).toBe(true);
    expect(thrown).toHaveBeenCalledTimes(2);
  });

  it("goes on after a tap, after a thumb's drift, and after a drag downwards", () => {
    expect(gesture(0, 0)).toBe(false);
    expect(gesture(8, 1)).toBe(false);
    expect(gesture(3, 120)).toBe(false);
    expect(thrown).not.toHaveBeenCalled();
  });

  it("throws nothing when the browser takes the gesture back", () => {
    gesture(160, 4, "pointercancel");
    expect(thrown).not.toHaveBeenCalled();
  });

  it("throws nothing once the finger that stayed has opened the card's panel", () => {
    press.answered = true;
    gesture(160, 4);
    press.answered = false;
    expect(thrown).not.toHaveBeenCalled();
  });
});
