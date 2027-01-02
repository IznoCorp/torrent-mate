// Opening a panel over four hundred cards asked the page's computed style between two writes, and the browser restyled
// every element of the page each time: a phone stood still for it. The window's width answers without a style.
import { afterEach, describe, expect, it, vi } from "vitest";
import { isDesktop } from "./desk";

afterEach(() => void vi.unstubAllGlobals());

describe("whether the shell is drawn for a desktop", () => {
  it.each([true, false])("is the window's width, and no style is computed for it (%s)", (wide) => {
    const styled = vi.fn(() => ({ getPropertyValue: () => (wide ? "1" : "0") }));
    vi.stubGlobal("getComputedStyle", styled);
    vi.stubGlobal("document", { documentElement: {} });
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: wide && query === "(min-width: 64rem)" }));

    expect(isDesktop()).toBe(wide);
    expect(styled).not.toHaveBeenCalled();
  });
});
