// A verb on a link answers the plain click alone: a modified one is the browser's, which opens a tab.
//
// WHAT MAKES THIS NON-VACUOUS. The real listener runs over a link and a button carrying the same verb: one that
// answered every click would take the new tab from the reader, one that left every link alone would reload the page.
import { beforeEach, describe, expect, it, vi } from "vitest";

type Heard = (event: Event) => void;
const listeners = new Map<string, Heard[]>();
vi.stubGlobal("document", {
  body: null, addEventListener: (name: string, heard: Heard) => void listeners.set(name, [...(listeners.get(name) ?? []), heard]),
});

const { installVerbs, registerVerb } = await import("./verbs");
installVerbs();
const act = vi.fn();
registerVerb("link-probe", act);

/**
 * Clicks an element carrying the verb.
 *
 * @param tagName What it is.
 * @param keys The modifiers held.
 * @returns The event, its refusals recorded.
 */
function click(tagName: "A" | "BUTTON", keys: Partial<MouseEvent> = {}) {
  const target = {
    dataset: { linkProbe: "value" }, parentElement: null, tagName, textContent: "", hasAttribute: () => tagName === "A",
    getAttribute: () => null, setAttribute: () => undefined, removeAttribute: () => undefined, closest: () => null,
  };
  const event = {
    target, button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, ...keys,
    preventDefault: vi.fn(), stopPropagation: vi.fn(), stopImmediatePropagation: vi.fn(),
  };
  for (const heard of listeners.get("click") ?? []) heard(event as unknown as Event);
  return event;
}

beforeEach(() => act.mockClear());

describe("a verb on a link", () => {
  it("answers the plain click, in place of the browser", () => {
    expect(click("A").preventDefault).toHaveBeenCalled();
    expect(act).toHaveBeenCalledTimes(1);
  });

  it.each([["metaKey"], ["ctrlKey"], ["shiftKey"]])("leaves a click with %s to the browser", (key) => {
    expect(click("A", { [key]: true }).preventDefault).not.toHaveBeenCalled();
    expect(act).not.toHaveBeenCalled();
  });

  it("tells a button's verb that Shift was held", () => {
    click("BUTTON", { shiftKey: true });
    click("BUTTON");
    expect(act.mock.calls.map((call) => call[2])).toEqual([true, false]);
  });
});
