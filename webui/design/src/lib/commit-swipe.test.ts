// What a thrown row leaves behind it: the click a mouse sends after the drag opens nothing, and a gesture the browser
// takes back decides nothing.
import { beforeEach, describe, expect, it, vi } from "vitest";

const heard = vi.hoisted(() => {
  class Element_ {}
  const listeners: Record<string, ((event: unknown) => void)[]> = {};
  const add = (name: string, listener: (event: unknown) => void) => { (listeners[name] ??= []).push(listener); };
  vi.stubGlobal("HTMLElement", Element_);
  vi.stubGlobal("window", { addEventListener: add });
  return { Element_, listeners, add };
});

const press = vi.hoisted(() => ({ answered: false }));
vi.mock("./press-arbitration", async (original) => ({ ...(await original<object>()), pressAnswered: () => press.answered }));

const { installCommitSwipe } = await import("./commit-swipe");
const { keepPicturesInPlace } = await import("./picture-drag");

const thrown = { left: vi.fn(), right: vi.fn() };
const frame = { addEventListener: heard.add } as unknown as HTMLElement;
installCommitSwipe(frame, { rows: ".row", onLeft: thrown.left, onRight: thrown.right });
keepPicturesInPlace(frame);

const card = Object.assign(new heard.Element_(), {
  style: {} as Record<string, string>, classList: { add: () => undefined, remove: () => undefined },
});
const row = Object.assign(new heard.Element_(), { dataset: {} as Record<string, string>, isConnected: true, querySelector: () => card });
const tell = (name: string, event: unknown) => (heard.listeners[name] ?? []).forEach((listener) => listener(event));

/**
 * One gesture on a row, then the click a mouse sends after it.
 *
 * @param across How far it travels to the side.
 * @param end What ends it.
 * @returns Whether the click was stopped.
 */
function gesture(across: number, end = "pointerup"): boolean {
  tell("pointerdown", { target: { closest: () => row }, isPrimary: true, clientX: 100, clientY: 100 });
  if (across !== 0) tell("pointermove", { clientX: 100 + across, clientY: 102 });
  tell(end, {});
  const stop = vi.fn();
  tell("click", { detail: 1, preventDefault: vi.fn(), stopImmediatePropagation: stop });
  return stop.mock.calls.length > 0;
}

beforeEach(() => void (thrown.left.mockClear(), thrown.right.mockClear()));

describe("the click after a row was dragged", () => {
  it("is stopped, whether the row was thrown or brought back", () => {
    expect(gesture(140)).toBe(true);
    expect(gesture(-140)).toBe(true);
    expect(gesture(40)).toBe(true);
    expect([thrown.left.mock.calls.length, thrown.right.mock.calls.length]).toEqual([1, 1]);
  });

  it("goes on after a tap and after a thumb's drift", () => {
    expect(gesture(0)).toBe(false);
    expect(gesture(8)).toBe(false);
  });
});

describe("a gesture the browser takes back", () => {
  it("throws no row, however far it had gone", () => {
    gesture(140, "pointercancel");
    expect(thrown.right).not.toHaveBeenCalled();
    expect(card.style.transform).toBe("");
  });
});

// FIREFOX DRAGS THE PICTURE OF A LINK that is not draggable itself, and takes the gesture from the swipe.
describe("a picture under a dragging mouse", () => {
  it("is never picked up, and a text still is", () => {
    const picked = (isPicture: boolean) => {
      const prevent = vi.fn();
      tell("dragstart", { target: { closest: (selector: string) => (selector === "img" && isPicture ? {} : null) }, preventDefault: prevent });
      return prevent.mock.calls.length === 0;
    };
    expect(picked(true)).toBe(false);
    expect(picked(false)).toBe(true);
  });

  it("throws nothing once the finger that stayed has opened the row's panel", () => {
    press.answered = true;
    gesture(160);
    press.answered = false;
    expect(thrown.right).not.toHaveBeenCalled();
  });
});
