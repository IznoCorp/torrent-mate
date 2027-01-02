// The last line of a follow's row is cut where a phone ends: « suivi depuis le 3 juillet · 13 recherches · prochain é… »
// lost the one fact looked for.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { rightsOf } from "../../lib/rights";
import { followCaption, followedNote } from "./follow-caption";
import type { Follow } from "./types";

const RIGHTS = rightsOf(undefined);
const NEXT = "the next episode";
const FOLLOW = { title: "The Quiet Tin Orchard", kind: "show", status: "pending", addedAt: 1_700_000_000, searches: 13 } as Follow;

describe("the last line of a follow's row", () => {
  beforeEach(async () => { await i18next.changeLanguage("fr"); });

  it("says the next episode's date first", () => {
    expect(followCaption(FOLLOW, RIGHTS, NEXT)).toMatch(new RegExp(`^${NEXT} · `));
  });

  it("leaves the number of searches to the panel", () => {
    const searches = i18next.t("screens.acquisition.searchesMany", { count: 13 });
    expect(followCaption(FOLLOW, RIGHTS, NEXT)).not.toContain(searches);
    expect(followedNote(FOLLOW, RIGHTS)).toContain(searches);
  });
});
