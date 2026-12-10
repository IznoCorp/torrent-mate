// A navigation group draws its line only once its first entry is above the cut.
//
// WHAT THIS HOLDS, AND WHAT IT CANNOT. The decision, on the geometry the menu measures. Whether one
// line is PAINTED between the last entry seen and the appearance — the defect itself — needs a
// layout: `webui/harness/drawer_dividers.py` reads it in a browser.
import { describe, expect, it } from "vitest";
import { ruled } from "./drawer-rules";

// The pinned menu at 1280 × 660: the navigation's cut at 424 px, « Configuration »'s first entry
// (« Réglages ») ending at 497 px, under its heading at 428.
const CUT = 424;

describe("a navigation group's line", () => {
  it("is not drawn while the group's first entry ends below the cut", () => {
    expect(ruled(497, CUT)).toBe(false);
    // Cut through the entry: the entry is not seen whole, its line would separate nothing whole.
    expect(ruled(CUT + 10, CUT)).toBe(false);
  });

  it("is drawn once the first entry ends above the cut, or on it", () => {
    expect(ruled(300, CUT)).toBe(true);
    expect(ruled(CUT, CUT)).toBe(true);
  });

  it("forgives half a pixel, the rounding of a fractional layout", () => {
    expect(ruled(CUT + 0.4, CUT)).toBe(true);
    expect(ruled(CUT + 0.6, CUT)).toBe(false);
  });
});
