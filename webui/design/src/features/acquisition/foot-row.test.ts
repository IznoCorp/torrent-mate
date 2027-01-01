// Two acts at a card's foot keep their words on one line: they share a row where both fit, and stack where they do not.
//
// WHAT MAKES THIS NON-VACUOUS. `flex-1` gives each child a basis of zero, so the two never wrapped: at 390 « Ne plus
// attendre cette saison » stood on three lines beside « Prendre les épisodes ». A basis of the words' own width
// is what lets the row wrap, and a long act balances its words.
import { describe, expect, it } from "vitest";

import { footRow } from "./variants";

describe("a card's row of acts", () => {
  it("wraps by the width of its words, and balances a line that must break", () => {
    const classes = footRow().split(" ");
    expect(classes).toContain("[&>*]:[flex:1_0_max-content]");
    expect(classes).toContain("[&>*]:max-w-full");
    expect(classes).toContain("[&>*]:[text-wrap:balance]");
    expect(classes).not.toContain("[&>*]:flex-1");
  });
});
