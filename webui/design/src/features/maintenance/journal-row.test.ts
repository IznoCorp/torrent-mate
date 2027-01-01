// A journal row says what was done to a medium of ITS kind, and where the operator acted (row 536 D20).
//
// « aucun épisode écrasé » is said of a series' regenerated sheets; under a film it claimed there were episodes. The
// row now carries the kind the index holds, and the sentence follows it: a film's has no episode in it, a show's keeps
// it, and a medium the index does not know says neither.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";
import { journalLines, journalRow } from "./compose";

await i18next.changeLanguage("fr");

const AT = Date.parse("2026-12-21T16:37:00Z") / 1000;
const row = (extra: object) => ({
  at: AT, op: "metadata-refresh", path: "/medias/Primer (2004)/Primer.nfo", title: "Primer (2004)", actor: "web", runUid: null, ...extra,
}) as unknown as Parameters<typeof journalRow>[0];

describe("a journal row's sentence", () => {
  // Replayed on dev, 2026-12-26: « métadonnées et visuels régénérés » was said of a rescrape that wrote the sheet alone.
  it("names what was really written, and nothing else", () => {
    expect(journalRow(row({ kind: "movie", rewritten: ["nfo"] })).secondaryLine)
      // french-ok: the rendered line
      .toBe("réécrit : fiche de métadonnées · depuis l'interface");
    expect(journalRow(row({ kind: "show", actor: "dispatch", rewritten: ["nfo", "artwork", "trailer"] })).secondaryLine)
      // french-ok: the rendered line
      .toBe("réécrit : fiche de métadonnées, visuels, bande-annonce, aucun épisode écrasé · par le pipeline");
  });

  it("names no episode under a film, and says the interface acted", () => {
    expect(journalRow(row({ kind: "movie" })).secondaryLine)
      // french-ok: the rendered line
      .toBe("fichiers d'accompagnement réécrits (le journal ne notait pas encore lesquels) · depuis l'interface");
  });

  it("keeps « aucun épisode écrasé » for a show", () => {
    expect(journalRow(row({ kind: "show", title: "Silo (2023)", actor: "dispatch" })).secondaryLine)
      // french-ok: the rendered line
      .toBe("fichiers d'accompagnement réécrits (le journal ne notait pas encore lesquels), aucun épisode écrasé · par le pipeline");
  });

  it("says a merge replaced episodes, never a show's whole content", () => {
    const said = (kind: string | null) => journalRow(row({ kind, op: "overwrite" })).secondaryLine;
    expect(said("show")).toContain("des épisodes remplacés par une nouvelle version"); // french-ok: the rendered line
    expect(said("movie")).toContain("contenu remplacé par une nouvelle version"); // french-ok: the rendered line
    expect(said(null)).toContain("contenu remplacé par une nouvelle version"); // french-ok: the rendered line
  });

  it("claims no episode for a medium the index does not know", () => {
    expect(journalRow(row({ kind: null, title: null })).secondaryLine)
      // french-ok: the rendered line
      .toBe("fichiers d'accompagnement réécrits (le journal ne notait pas encore lesquels) · depuis l'interface");
  });

  it("words a deletion the same whatever the kind", () => {
    expect(journalRow(row({ op: "delete", kind: "movie" })).secondaryLine)
      // french-ok: the rendered line
      .toBe("supprimé · depuis l'interface");
  });
});

// Preprod reading, 2026-12-27: « Mandibules (2020) … .mkv — supprimé » was the download gone with its torrent, the
// film still in the library.
describe("a deletion's line", () => {
  it.each([
    ["download", "téléchargement supprimé avec son torrent"], // french-ok: rendered
    ["library-folder", "dossier supprimé de la médiathèque"], // french-ok: rendered
    ["library-file", "fichier supprimé de la médiathèque"], // french-ok: rendered
    ["index", "fiche retirée de l'index, son dossier n'était déjà plus là"], // french-ok: rendered
    ["index-duplicate", "fiche en double retirée de l'index, aucun fichier supprimé"], // french-ok: rendered
    ["work", "élément de travail supprimé, hors de la médiathèque"], // french-ok: rendered
    ["quarantined", "dossier de la zone de tri mis en quarantaine, rien n'est supprimé"], // french-ok: rendered
  ])("says what was deleted: %s", (removed, said) => {
    const line = journalRow(row({ op: "delete", kind: "movie", removed })).secondaryLine ?? "";
    expect(line.startsWith(said) && line.endsWith("interface"), line).toBe(true);
  });
});

// A folder half of which was still on the disk read « dossier supprimé de la médiathèque ».
describe("an act that stopped part-way", () => {
  it("says that a folder's deletion left some of it on the disk", () => {
    const line = journalRow(row({ op: "delete", kind: "movie", removed: "library-folder", partial: true })).secondaryLine;
    expect(line).toContain(i18next.t("screens.maintenance.partial.library-folder"));
    // french-ok: the words of a folder wholly gone
    expect(line).not.toContain("dossier supprimé");
  });

  it("says it of any other act, after what it did", () => {
    expect(journalRow(row({ op: "move", partial: true })).secondaryLine)
      .toContain(i18next.t("screens.maintenance.partial.other", { sentence: i18next.t("screens.maintenance.op.move") }));
  });
});

// A deletion the server stopped in the middle of, or that still runs, read as done.
describe("an act whose end is not known", () => {
  it("never says the folder deleted", () => {
    const line = journalRow(row({ op: "delete", kind: "movie", removed: "library-folder", unconfirmed: true })).secondaryLine;
    expect(line).toContain(i18next.t("screens.maintenance.unconfirmed.library-folder"));
    // french-ok: the words of a folder wholly gone
    expect(line).not.toContain("dossier supprimé");
  });

  it("says it of any other act, after what it was", () => {
    const sentence = i18next.t("screens.maintenance.removed.download");
    expect(journalRow(row({ op: "delete", removed: "download", unconfirmed: true })).secondaryLine)
      .toContain(i18next.t("screens.maintenance.unconfirmed.other", { sentence }));
  });
});

// Journeys of 2026-12-25: a line's title comes from the live index, so every past line of a medium deleted since
// has none — and was named by its path's last segment, a sidecar's file name.
describe("a journal row about a medium the index no longer holds", () => {
  it("names the medium's folder, not the sidecar regenerated in it", () => {
    expect(journalRow(row({ title: null, kind: null, path: "/medias/Nosferatu (1922)/Nosferatu.nfo" })).label)
      .toBe("Nosferatu (1922)");
    expect(journalRow(row({ title: null, kind: null, path: "/medias/Nosferatu (1922)/poster.jpg" })).label)
      .toBe("Nosferatu (1922)");
  });

  // The rehearsal of 2026-12-30: « Saison 03 · fichier supprimé de la médiathèque » named no show.
  it.each([
    "/medias/Nicky Larson (1987)/Saison 03/S03E01 - Un-thumb.jpg",
    "/medias/Nicky Larson (1987)/Season 3/S03E01 - One.mkv",
    "/medias/Nicky Larson (1987)/Specials/S00E01.mkv",
    "/medias/Nicky Larson (1987)/Saison 03",
    "/medias/Nicky Larson (1987)/Saison 03/Trailers/x.mp4",
  ])("names the show, never its season's folder: %s", (path) => {
    expect(journalRow(row({ op: "delete", removed: "library-file", title: null, kind: null, path })).label)
      .toBe("Nicky Larson (1987)");
  });

  it("still names a deleted folder by its own name", () => {
    expect(journalRow(row({ op: "delete", title: null, kind: null, path: "/medias/Le Kid (1921)" })).label)
      .toBe("Le Kid (1921)");
  });
});

// A rename's line was titled by its medium and named neither the file nor what it became.
describe("a rename", () => {
  const renamed = { op: "move", path: "/medias/Demo/Saison 01/S01E12 - Demo.mkv", title: "Demo", renamedTo: "S01E05 - Five.mkv" };

  it("says the old and the new name", () => {
    const line = journalRow(row(renamed)).secondaryLine;
    expect(line).toContain("S01E12 - Demo.mkv");
    expect(line).toContain("S01E05 - Five.mkv");
    expect(line).not.toContain("/medias");
  });

  it("says no name its row does not hold", () => {
    expect(journalRow(row({ ...renamed, renamedTo: null })).secondaryLine).toContain(i18next.t("screens.maintenance.op.move"));
  });

  it("tells a closed correction from a move that stopped", () => {
    const line = journalRow(row({ ...renamed, op: "correction-closed", renamedTo: null })).secondaryLine;
    expect(line).toContain(i18next.t("screens.maintenance.op.correction-closed"));
    expect(line).not.toContain(i18next.t("screens.maintenance.op.move"));
  });
});

// The replay of 2026-12-29: « .replaced » and « 6de553287a85-Friends (1994) » stood for a show in the journal.
describe("the line of what a correction did to a folder's files", () => {
  const kept = (act: string, extra: object = {}) => journalRow(row({
    op: "move", path: "/medias/.torrentmate-kept/6de553287a85-Friends (1994)/.replaced/tvshow.nfo", title: "Friends (1994)",
    kept: act, ...extra,
  }));

  it.each([
    ["kept-apart", {}, "« tvshow.nfo » mis de côté : son dossier est devenu celui d'un autre média"], // french-ok: rendered
    ["put-back", {}, "« tvshow.nfo » remis à sa place : la mise de côté n'a pas abouti"], // french-ok: rendered
    ["given-back", {}, "« tvshow.nfo » rendu à son dossier"], // french-ok: rendered
    ["exchanged", {}, "« tvshow.nfo » mis de côté : le fichier rendu au dossier a pris sa place"], // french-ok: rendered
    ["exchanged", { op: "delete" }, "« tvshow.nfo » supprimé : le fichier rendu au dossier a pris sa place"], // french-ok: rendered
    ["discarded", { op: "delete" }, "fichiers mis de côté, supprimés définitivement"], // french-ok: rendered
    ["vertical-trailer", {}, "« tvshow.nfo » mis de côté : bande-annonce verticale"], // french-ok: rendered
  ])("names the medium and says what happened: %s %o", (act, extra, sentence) => {
    const line = kept(act, extra);
    expect(line.label).toBe("Friends (1994)");
    expect(line.secondaryLine?.replace(/\u00a0/g, " ")).toBe(`${sentence} · depuis l'interface`); // french-ok: rendered
  });
});

// The rehearsal of 2026-12-30: a correction wrote 150 lines, its return 300, and nothing else was in sight.
describe("one act on a show's files", () => {
  const lines = (count: number, extra: (index: number) => object) => Array.from({ length: count }, (_, index) => row({
    op: "move", path: `/medias/Nicky Larson (1987)/Saison 01/S01E${index}.jpg`, title: "City Hunter (1985)", at: AT - index, ...extra(index),
  }));
  const alone = row({ op: "delete", removed: "library-folder", title: "Misery (1990)", at: AT + 60 });
  const plain = (text: string | undefined) => text?.replace(/\u00a0/g, " ");

  it("is one line that counts them, each file under it", () => {
    const drawn = journalLines([alone, ...lines(150, () => ({ kept: "kept-apart", act: "a" }))], false);
    expect(drawn.map((line) => line.label)).toEqual(["Misery (1990)", "City Hunter (1985)"]);
    expect(drawn[0].each).toBeUndefined();
    // french-ok: the rendered line
    expect(plain(drawn[1].secondaryLine)).toBe("150 fichiers mis de côté : leur dossier est devenu celui d'un autre média · depuis l'interface");
    expect(drawn[1].each).toHaveLength(150);
    expect(drawn[1].each?.[0]).toContain("S01E0.jpg");
  });

  it("counts the vertical trailers taken out of one medium", () => {
    const [line] = journalLines(lines(3, () => ({ kept: "vertical-trailer", act: "v" })), false);
    // french-ok: the rendered line
    expect(plain(line.secondaryLine)).toBe("3 bandes-annonces verticales mises de côté · depuis l'interface");
  });

  it("tells a return by the files given back, named by their medium", () => {
    const pairs = lines(6, (index) => (index % 2 === 0
      ? { op: "delete", kept: "exchanged", removed: "library-file", title: "Nicky Larson (1987)", act: "b" } : { kept: "given-back", act: "b" }));
    const [line, ...rest] = journalLines(pairs, false);
    expect(rest).toEqual([]);
    expect(line.label).toBe("City Hunter (1985)");
    // french-ok: the rendered line
    expect(line.secondaryLine).toBe("3 fichiers rendus à leur dossier, dont 3 à la place de ceux que l'application avait mis · depuis l'interface");
  });

  it("counts renames, and says when more is still to be read", () => {
    const renamed = lines(4, () => ({ renamedTo: "x.mkv", act: "c" }));
    expect(journalLines(renamed, false)[0].secondaryLine).toContain("4 fichiers renommés ·"); // french-ok: rendered
    expect(journalLines(renamed, true)[0].secondaryLine).toContain("la suite n'est pas encore lue"); // french-ok: rendered
    expect(journalLines([...renamed, row({ at: AT - 900 })], true)[0].secondaryLine).not.toContain("la suite"); // french-ok: rendered
  });

  it("never merges two acts, two moments, a line cut on the way, nor lines of no act", () => {
    const one = lines(3, () => ({ act: "a" }));
    expect(journalLines([...one, ...lines(3, () => ({ act: "b" }))], false)).toHaveLength(2);
    expect(journalLines([...one, ...lines(3, (index) => ({ act: "a", at: AT - 3600 - index }))], false)).toHaveLength(2);
    expect(journalLines(lines(4, (index) => ({ act: "a", unconfirmed: index === 3 })), false)).toHaveLength(2);
    expect(journalLines(lines(5, () => ({ act: null })), false)).toHaveLength(5);
    expect(journalLines(lines(2, () => ({ act: "a" })), false)).toHaveLength(2);
  });
});
