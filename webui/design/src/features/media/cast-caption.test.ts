// A cast member's name wraps on a syllable (preprod reading, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The caption sits in a 74 px figure and broke ANYWHERE, so a long surname lost
// its last letter to the next line. The classes are read: the document is `lang="fr"`, so the browser
// hyphenates, and a break never leaves fewer than two letters.
import { describe, expect, it } from "vitest";
import { castCaption } from "./variants";

describe("the cast caption", () => {
  it("hyphenates rather than breaking anywhere", () => {
    const classes = castCaption();
    expect(classes).toContain("hyphens-auto");
    expect(classes).toContain("[hyphenate-limit-chars:6_3_2]");
    expect(classes).not.toContain("[overflow-wrap:anywhere]");
  });
});
