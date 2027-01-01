// SIDE BY SIDE, OR ONE AT A TIME (choice 5A of 2027-01-01): decided by the width the split has, on a desktop only.
import { describe, expect, it } from "vitest";
import { fitsBeside } from "./beside";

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
