// SIDE BY SIDE, OR ONE AT A TIME (choice 5A of 2027-01-01): decided by the width the split has, on a desktop only.
import { describe, expect, it } from "vitest";
import { fitsBeside, PANEL_BESIDE_QUERY } from "./beside";

describe("whether a list and its detail stand side by side", () => {
  it("holds on a desktop whose container is wide enough, 1024 with the menu open included", () => {
    // 1024 less the 288 px menu, less the page's own padding.
    expect(fitsBeside(true, 708)).toBe(true);
    expect(fitsBeside(true, 671)).toBe(false);
  });

  it("never holds off a desktop, however wide the container", () => {
    expect(fitsBeside(false, 900)).toBe(false);
  });
});

describe("how wide each use asks the window to be", () => {
  it("reads the panel beside its list by the window, from 1280 up", () => {
    expect(PANEL_BESIDE_QUERY).toBe("(min-width: 80rem)");
  });
});
