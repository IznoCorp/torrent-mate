// What a title reads as.
import { describe, expect, it } from "vitest";
import { initials } from "./titles";

describe("the initials of a title whose word opens on an emoji", () => {
  it("keeps the emoji whole", () => {
    expect(initials("Soirée \u{1F3AC} pyjama")).toBe("S\u{1F3AC}"); // french-ok: a title
  });
});
