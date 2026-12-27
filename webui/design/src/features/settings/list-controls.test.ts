// The list field's controls are drawn, and a finger wide.
//
// WHAT MAKES THIS NON-VACUOUS. « Monter » and « Descendre » were 4 × 4 px: their icon had no size of its own and no
// rule named them (rehearsal, 2026-12-27). A control that sizes neither its box nor its icon fails here.
import { describe, expect, it } from "vitest";
import { listMove, listRemove } from "./variants";

describe("a list field's icon buttons", () => {
  it.each([["move", listMove()], ["remove", listRemove()]])("%s: 44 px, and an icon sized by the button", (_name, classes) => {
    expect(classes).toContain("w-[44px]");
    expect(classes).toContain("h-[44px]");
    expect(classes).toMatch(/\[&>svg\]:w-\[1[68]px\]/);
    expect(classes).toMatch(/\[&>svg\]:h-\[1[68]px\]/);
  });
});
