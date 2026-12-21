// A journal row says what was done to a medium of ITS kind, and where the operator acted (row 536 D20).
//
// « aucun épisode écrasé » is said of a series' regenerated sheets; under a film it claimed there were episodes. The
// row now carries the kind the index holds, and the sentence follows it: a film's has no episode in it, a show's keeps
// it, and a medium the index does not know says neither.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { journalRow } from "./compose";

await i18next.changeLanguage("fr");

const AT = Date.parse("2026-12-21T16:37:00Z") / 1000;
const row = (extra: object) => ({
  at: AT, op: "metadata-refresh", path: "/medias/Primer (2004)/Primer.nfo", title: "Primer (2004)", actor: "web", runUid: null, ...extra,
}) as unknown as Parameters<typeof journalRow>[0];

describe("a journal row's sentence", () => {
  it("names no episode under a film, and says the interface acted", () => {
    expect(journalRow(row({ kind: "movie" })).secondaryLine)
      // french-ok: the rendered line
      .toBe("métadonnées et visuels régénérés · depuis l'interface");
  });

  it("keeps « aucun épisode écrasé » for a show", () => {
    expect(journalRow(row({ kind: "show", title: "Silo (2023)", actor: "dispatch" })).secondaryLine)
      // french-ok: the rendered line
      .toBe("métadonnées et visuels régénérés, aucun épisode écrasé · par le pipeline");
  });

  it("claims no episode for a medium the index does not know", () => {
    expect(journalRow(row({ kind: null, title: null })).secondaryLine)
      // french-ok: the rendered line
      .toBe("métadonnées et visuels régénérés · depuis l'interface");
  });

  it("words a deletion the same whatever the kind", () => {
    expect(journalRow(row({ op: "delete", kind: "movie" })).secondaryLine)
      // french-ok: the rendered line
      .toBe("supprimé · depuis l'interface");
  });
});
