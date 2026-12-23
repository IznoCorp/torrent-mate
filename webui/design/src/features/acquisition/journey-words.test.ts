// The journey panel's words. Every block reason the contract can serve has its words, in both catalogues: the journey's
// « bloqué — <cause> » line printed the raw key `surfaces.ladder.causeShort.plex_match` for a
// reason fr.json did not list (row 836, L2).
import { describe, expect, it } from "vitest";
import contract from "../../../../../contract/openapi.json";
import EN from "../../i18n/en.json";
import FR from "../../i18n/fr.json";

// The reasons the contract's `BlockReason` enumerates, read from the contract itself.
const REASONS: string[] = (contract as { components: { schemas: { BlockReason: { enum: string[] } } } })
  .components.schemas.BlockReason.enum;

describe("the journey's block line", () => {
  it("reads a non-empty enum from the contract", () => {
    expect(REASONS.length).toBeGreaterThan(0);
  });

  it.each(REASONS)("words the reason %s in French and in English", (reason) => {
    const fr = (FR.surfaces.ladder.causeShort as Record<string, string>)[reason];
    const en = (EN.surfaces.ladder.causeShort as Record<string, string>)[reason];
    expect(fr, `fr.json surfaces.ladder.causeShort.${reason}`).toBeTruthy();
    expect(en, `en.json surfaces.ladder.causeShort.${reason}`).toBeTruthy();
  });
});

// The decision block's « when » row: its caption stands before what `dayStampOf` says, which names
// today and yesterday by word — « Le hier, 13 h 39 » put an article before a relative day (L2).
describe("the decision block's moment row", () => {
  // An article a French caption would put before a day, which a relative day never takes.
  const ARTICLE = /^(le|la|les|l')$/i;

  it("has a caption that is no article, so it reads before « hier » and « aujourd'hui »", () => {
    expect(FR.surfaces.decision.when).not.toMatch(ARTICLE);
    expect(EN.surfaces.decision.when).not.toMatch(/^on$/i);
  });
});
