// A layer's entry control wears the focus ring only for a reader who is not using a pointer
// (dev pass 2026-12-22, N4): the sheet's and Réglages › Classement's « Retour » showed a
// permanent orange ring after a tap, because a script's `focus()` is drawn with the ring when
// nothing was focused before. The rule is here; what the focus manager does with it is in
// `focus-pointer-arrival.test.ts`; the browser's drawing is measured by the report's Playwright run.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { arrivalFocusRings } from "./input-modality";

describe("the ring on a layer's arrival", () => {
  it("is not drawn after a pointer", () => {
    expect(arrivalFocusRings("pointer")).toBe(false);
  });

  it("is drawn after the keyboard only, not while nothing was pressed yet", () => {
    expect(arrivalFocusRings("keyboard")).toBe(true);
    expect(arrivalFocusRings(null)).toBe(false);
  });
});

describe("the listeners that record the last input", () => {
  const heard: { type: string; handler: () => void; capture: unknown }[] = [];

  beforeEach(() => {
    heard.length = 0;
    vi.stubGlobal("document", {
      addEventListener: (type: string, handler: () => void, capture: unknown) => heard.push({ type, handler, capture }),
    });
    vi.resetModules();
  });
  afterEach(() => vi.unstubAllGlobals());

  /** Fires every listener of one event type. */
  const fire = (type: string) => heard.filter((one) => one.type === type).forEach((one) => one.handler());

  it("record a pointer, then a key, in the capture phase", async () => {
    const { installModality, lastModality } = await import("./input-modality");
    installModality();

    expect(lastModality()).toBeNull();
    fire("pointerdown");
    expect(lastModality()).toBe("pointer");
    fire("keydown");
    expect(lastModality()).toBe("keyboard");
    expect(heard.map((one) => one.capture)).toEqual([true, true]);
  });

  it("add nothing the second time", async () => {
    const { installModality } = await import("./input-modality");
    installModality();
    installModality();

    expect(heard).toHaveLength(2);
  });
});
