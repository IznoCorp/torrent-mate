// The toast after a follow claims no place in « Suivis » the list does not give.
//
// WHAT MAKES THIS NON-VACUOUS. The list is sorted by urgency: a follow just made came last while its toast said it
// stood at the top. The sentence is read in both languages, and « Nouveau », which is true, stays.
import { describe, expect, it } from "vitest";

import i18next from "../../i18n";

describe("the words after a follow", () => {
  it.each([["fr", /en tête/, "Nouveau"], ["en", /at the top/, "New"]] as const)(
    "name « Suivis » and claim no rank in %s", async (language, rank, mark) => {
      await i18next.changeLanguage(language);
      for (const key of ["verbs.follows.added", "verbs.follows.followed"]) {
        const said = i18next.t(key, { title: "Nebula" });
        expect(said).not.toMatch(rank);
        expect(said).toContain(mark);
      }
    },
  );
});
