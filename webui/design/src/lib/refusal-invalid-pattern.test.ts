// A category rule whose pattern does not compile is refused with a reason of its own, and the screen words it.
//
// WHAT MAKES THIS NON-VACUOUS. The server refuses the save with `configuration.invalid` and the code
// `invalid_pattern` on the rule's key; without words of its own the screen said « une valeur n'est pas acceptée »,
// which names no pattern. The sentence is written out here, not read back from the catalogue.
import { describe, expect, it } from "vitest";
import i18next from "../i18n";
import { refusalWords } from "./refusal";

describe("a refused configuration's own reasons", () => {
  it("says an invalid pattern as one", async () => {
    await i18next.changeLanguage("fr");
    const said = refusalWords(
      { code: "configuration.invalid", params: { keys: ["category_rules.0.path_regex"], codes: ["invalid_pattern"] } },
      "refusals.internal",
    );
    expect(said).toContain("expression régulière"); // french-ok: the reason's own words
  });
});
