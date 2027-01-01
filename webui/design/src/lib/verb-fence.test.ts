// A place fenced off from the verbs of what holds it: Découvrir's column sits in a card that opens its panel on a tap,
// and a tap on the column's words opens nothing.
import { describe, expect, it, vi } from "vitest";

const listeners: ((event: Event) => void)[] = [];
vi.stubGlobal("document", { body: null, addEventListener: (_name: string, heard: (event: Event) => void) => listeners.push(heard) });

const { installVerbs, registerVerb } = await import("./verbs");
installVerbs();

/**
 * An element the listener can walk.
 *
 * @param dataset Its data attributes.
 * @param parentElement What holds it.
 * @returns The element.
 */
const element = (dataset: Record<string, string>, parentElement: HTMLElement | null) => ({
  dataset, parentElement, tagName: "DIV", textContent: "",
  getAttribute: () => null, setAttribute: () => undefined, removeAttribute: () => undefined, closest: () => null,
}) as unknown as HTMLElement;

describe("a verb fence", () => {
  it("keeps a tap from the verb of what holds it, and lets a verb inside answer", () => {
    const outer = vi.fn();
    const inner = vi.fn();
    registerVerb("fence-outer", outer);
    registerVerb("fence-inner", inner);
    const card = element({ fenceOuter: "card" }, null);
    const fence = element({ verbFence: "" }, card);
    const event = (target: HTMLElement) => ({ target, preventDefault: vi.fn(), stopPropagation: vi.fn(), stopImmediatePropagation: vi.fn() }) as unknown as Event;

    listeners.forEach((heard) => heard(event(element({}, fence))));
    expect(outer).not.toHaveBeenCalled();
    listeners.forEach((heard) => heard(event(element({ fenceInner: "act" }, fence))));
    expect(inner).toHaveBeenCalledTimes(1);
    listeners.forEach((heard) => heard(event(element({}, card))));
    expect(outer).toHaveBeenCalledTimes(1);
  });
});
