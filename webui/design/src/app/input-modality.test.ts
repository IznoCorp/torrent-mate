// A layer's entry control wears the focus ring only for a reader who is not using a pointer
// (dev pass 2026-12-22, N4): the sheet's and Réglages › Classement's « Retour » showed a
// permanent orange ring after a tap, because a script's `focus()` is drawn with the ring when
// nothing was focused before. The browser run (Playwright) measures the drawing; this holds the rule.
import { describe, expect, it } from "vitest";
import { arrivalFocusRings } from "./input-modality";

describe("the ring on a layer's arrival", () => {
  it("is not drawn after a pointer", () => {
    expect(arrivalFocusRings("pointer")).toBe(false);
  });

  it("is drawn after the keyboard, and when nothing was pressed yet", () => {
    expect(arrivalFocusRings("keyboard")).toBe(true);
    expect(arrivalFocusRings(null)).toBe(true);
  });
});
