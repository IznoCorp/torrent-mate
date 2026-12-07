// Maintenance's lines and its command panel are composed from ids and facts (K8-G3, G4, G5).
//
// WHAT MAKES THIS NON-VACUOUS. The seed carries no word any more, so a title or a journal
// line drawn here can only come from the interface's own resources.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { dayStampOf } from "../../lib/clock";
import ACTIONS from "../../mocks/seeds/maintenance-actions.json";
import JOURNAL from "../../mocks/seeds/deletion-journal.json";
import { actionWords, journalRow } from "./compose";

await i18next.changeLanguage("fr");

const AT = Date.parse("2026-08-12T13:25:00Z") / 1000;

describe("a command", () => {
  it("is named and described by the interface, from its id", () => {
    expect(actionWords("library-clean")).toEqual({
      title: "Nettoyer les disques", // french-ok: the rendered words
      description: "Supprime les répertoires .actors/, dossiers vides et fichiers junk des disques.", // french-ok: the rendered words
    });
  });

  it("holds v1's thirty-two actions, each worded, and none carries a word of its own", () => {
    expect(ACTIONS).toHaveLength(32);
    for (const action of ACTIONS) {
      expect(Object.keys(action).sort())
        .toEqual(["dryRun", "group", "id", "long", "risk", "unavailable"]);
      expect(actionWords(action.id).title).not.toBe(action.id);
    }
  });
});

describe("a row of the deletion journal", () => {
  it("says what was done and by whom, from the operation and the actor", () => {
    expect(journalRow({ at: AT, op: "metadata-refresh", path: "/medias/series/Silo (2023)", title: "Silo (2023)", actor: "dispatch", runUid: null }))
      .toEqual({
        label: "Silo (2023)",
        value: dayStampOf(AT),
        secondaryLine: "métadonnées et visuels régénérés, aucun épisode écrasé · par le pipeline", // french-ok: the rendered line
      });
  });

  it("names the folder when the server knows no title", () => {
    expect(journalRow({ at: AT, op: "delete", path: "/medias/movies/.actors", title: null, actor: "disk-clean", runUid: null }))
      .toMatchObject({ label: ".actors", secondaryLine: "supprimé · par le nettoyage des disques" }); // french-ok: the rendered line
  });

  it("is seeded as facts: no sentence in the seed", () => {
    expect(JOURNAL.rows.length).toBeGreaterThan(0);
    for (const row of JOURNAL.rows) {
      expect(Object.keys(row).sort()).toEqual(["actor", "at", "op", "path", "runUid", "title"]);
    }
  });
});
