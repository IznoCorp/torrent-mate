// A layer's entry control wears the focus ring only for a reader who is not using a pointer
// (dev pass 2026-12-22, N4): the sheet's and Réglages › Classement's « Retour » showed a
// permanent orange ring after a tap, because a script's `focus()` is drawn with the ring when
// nothing was focused before. The rule is here; what the focus manager does with it is in
// `focus-pointer-arrival.test.ts`; the browser's drawing is measured by the report's Playwright run.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { arrivalFocusRings } from "./input-modality";
// @ts-expect-error -- this project types no Node module; vitest runs in Node, and a CSS import reads empty here.
import { readFileSync } from "node:fs";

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
  const heard: { type: string; handler: (event: { key?: string }) => void; capture: unknown }[] = [];
  const root = new Map<string, string>();

  beforeEach(() => {
    heard.length = 0;
    root.clear();
    vi.stubGlobal("document", {
      addEventListener: (type: string, handler: (event: { key?: string }) => void, capture: unknown) =>
        heard.push({ type, handler, capture }),
      documentElement: { setAttribute: (name: string, value: string) => void root.set(name, value) },
    });
    vi.resetModules();
  });
  afterEach(() => vi.unstubAllGlobals());

  /** Fires every listener of one event type. */
  const fire = (type: string, key = "Tab") =>
    heard.filter((one) => one.type === type).forEach((one) => one.handler({ key }));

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

  it.each(["Shift", "Control", "Alt", "Meta", "Escape", "Enter", "c"])(
    "leave a pointer reader without the ring at « %s »",
    async (key) => {
      const { installModality, lastModality } = await import("./input-modality");
      installModality();
      fire("pointerdown");
      fire("keydown", key);

      expect(lastModality()).toBe("pointer");
      expect(root.get("data-input")).toBe("pointer");
    },
  );

  it.each(["Tab", "ArrowDown", "ArrowLeft", "/"])("give the ring back at « %s »", async (key) => {
    const { installModality, lastModality } = await import("./input-modality");
    installModality();
    fire("pointerdown");
    fire("keydown", key);

    expect(lastModality()).toBe("keyboard");
    expect(root.get("data-input")).toBe("keyboard");
  });

  it("record nothing of a modifier pressed before any input", async () => {
    const { installModality, lastModality } = await import("./input-modality");
    installModality();
    fire("keydown", "Shift");

    expect(lastModality()).toBeNull();
  });

  it("add nothing the second time", async () => {
    const { installModality } = await import("./input-modality");
    installModality();
    installModality();

    expect(heard).toHaveLength(2);
  });
});

describe("the ring a pointer reader did not ask for", () => {
  it("is withheld by the base layer's rule, a field's kept", () => {
    const rule = /:root\[data-input="pointer"\] :focus-visible:not\(input, textarea, select, \[contenteditable\]\) \{\s*outline: none;/;

    expect(readFileSync(new URL("../styles/base.css", import.meta.url), "utf8")).toMatch(rule);
  });
});
