// Maintenance's lines and its command panel are composed from ids and facts (K8-G3, G4, G5).
//
// WHAT MAKES THIS NON-VACUOUS. The seed carries no word any more, so a title or a journal
// line drawn here can only come from the interface's own resources.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { dayStampOf } from "../../lib/clock";
import ACTIONS from "../../mocks/seeds/maintenance-actions.json";
import JOURNAL from "../../mocks/seeds/deletion-journal.json";
import { actionLine, actionWords, journalRow } from "./compose";

await i18next.changeLanguage("fr");

const AT = Date.parse("2026-08-12T13:25:00Z") / 1000;

describe("a command", () => {
  it("is named and described by the interface, from its id", () => {
    expect(actionWords("library-clean")).toEqual({
      title: "Supprimer les restes des disques", // french-ok: the rendered words
      description: "Supprime les répertoires .actors/, les dossiers vides et les fichiers indésirables des disques.", // french-ok: the rendered words
    });
  });

  it("holds v1's thirty-four actions, each worded, and none carries a word of its own", () => {
    expect(ACTIONS).toHaveLength(34);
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
        labelWraps: true,
        value: dayStampOf(AT),
        // french-ok: the rendered line
        secondaryLine: "fichiers d'accompagnement réécrits (le journal ne notait pas encore lesquels), aucun épisode écrasé · par le pipeline",
      });
  });

  it("names the folder when the server knows no title", () => {
    expect(journalRow({ at: AT, op: "delete", path: "/medias/movies/.actors", title: null, actor: "disk-clean", runUid: null }))
      .toMatchObject({ label: ".actors", secondaryLine: "supprimé · par le nettoyage des disques" }); // french-ok: the rendered line
  });

  it("words the scrape and the release switch as themselves, never as the command line (row 838)", () => {
    // The contract's actor enum does not hold these two literals yet (the server's own PR adds them): the
    // words are ready, and a row served with either reads as what it is.
    const served = (actor: string) =>
      journalRow({ at: AT, op: "delete", path: "/staging/Silo", title: null, actor, runUid: null } as never).secondaryLine;
    const deleted = i18next.t("screens.maintenance.op.delete");
    expect(served("scrape")).toBe(`${deleted} · ${i18next.t("screens.maintenance.actor.scrape")}`);
    expect(served("reswitch")).toBe(`${deleted} · ${i18next.t("screens.maintenance.actor.reswitch")}`);
    // Each is its own words, never the command line a row of an unknown actor falls to.
    expect(served("scrape")).not.toContain(i18next.t("screens.maintenance.actor.cli"));
    expect(served("reswitch")).not.toContain(i18next.t("screens.maintenance.actor.cli"));
    expect(i18next.t("screens.maintenance.actor.scrape")).not.toContain("scrapage"); // french-ok: the word the operator refused
  });

  it("is seeded as facts: no sentence in the seed", () => {
    expect(JOURNAL.rows.length).toBeGreaterThan(0);
    for (const row of JOURNAL.rows) {
      const optional = ["rewritten", "partial", "unconfirmed", "removed", "renamedTo", "kept"];
      expect(Object.keys(row).filter((key) => !optional.includes(key)).sort()).toEqual(["actor", "at", "op", "path", "runUid", "title"]);
    }
  });
});

describe("what the review asked of Maintenance's lines", () => {
  it("names the person who asked for a deletion", () => {
    const row = { at: AT, op: "delete", path: "/medias/movies/Silo", title: "Silo", actor: "web", runUid: null, askedBy: "Invented Person" };
    expect(journalRow(row as never).secondaryLine).toContain("Invented Person");
  });

  it("words a deletion made from the command line", () => {
    expect(journalRow({ at: AT, op: "delete", path: "/medias/movies/Silo", title: "Silo", actor: "cli", runUid: null }).secondaryLine)
      .toBe("supprimé · en ligne de commande"); // french-ok: the rendered line
  });

  it("names an index row's deletion as what it is, never a bare number", () => {
    expect(journalRow({ at: AT, op: "delete", path: "index:media_item/12", title: null, actor: "web", runUid: null }).label)
      // french-ok: the rendered words
      .toBe("Entrée d'index nº 12");
    expect(JOURNAL.rows.some((row) => row.path.startsWith("index:"))).toBe(true);
  });

  it("puts no full stop before the « can be long » mark", () => {
    expect(actionLine({ id: "library-clean", long: true }))
      .toBe("Supprime les répertoires .actors/, les dossiers vides et les fichiers indésirables des disques · peut être long"); // french-ok: the rendered line
    expect(actionLine({ id: "library-clean", long: false })).toMatch(/des disques\.$/);
  });

  it("describes the commands in French, and says what the validation can delete", () => {
    const said = ACTIONS.map((action) => actionWords(action.id).description).join(" ");
    expect(said).not.toMatch(/\bjunk\b|\bartworks\b/i);
    expect(actionWords("library-validate").description).toContain("supprime les dossiers vides"); // french-ok: the rendered words
  });
});
