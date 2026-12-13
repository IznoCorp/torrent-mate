// A navigation group draws its line only once its heading is seen whole above the cut.
//
// WHAT THIS HOLDS, AND WHAT IT CANNOT. The decision, on the geometry the menu measures. Whether one
// line is PAINTED between the last entry seen and the appearance, and whether every heading seen has
// its line — the defects themselves — needs a layout: `webui/harness/drawer_dividers.py` reads them in
// a browser.
import { describe, expect, it } from "vitest";
import { ruled } from "./drawer-rules";

// The pinned menu at 1280 × 560: the navigation's cut at 324 px; « Système »'s heading text ending
// above it, at 311 px, its first entry ending below it.
const CUT = 324;
// The pinned menu at 1280 × 680: the cut at 444 px, in the leading under « CONFIGURATION »'s capitals,
// whose ink ends at 444.41 px and whose line box ends at 447 px.
const LEADING_CUT = 444;

describe("a navigation group's line", () => {
  it("is drawn once the heading's text ends above the cut, its entries below it", () => {
    expect(ruled(311, CUT)).toBe(true);
    expect(ruled(CUT, CUT)).toBe(true);
  });

  it("is drawn when the cut runs through the leading under the heading's ink", () => {
    expect(ruled(444.41, LEADING_CUT)).toBe(true);
  });

  it("is not drawn while any of the heading's text is below the cut", () => {
    // Cut through the heading: the heading is not seen whole, its line would separate nothing whole.
    expect(ruled(CUT + 6, CUT)).toBe(false);
    expect(ruled(CUT + 60, CUT)).toBe(false);
  });

  it("forgives half a pixel, the rounding of a fractional layout", () => {
    expect(ruled(CUT + 0.4, CUT)).toBe(true);
    expect(ruled(CUT + 0.6, CUT)).toBe(false);
  });
});
