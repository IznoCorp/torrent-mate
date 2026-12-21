// A folder dropped by hand that left the staging says so, in the words of a folder (row 529, D6).
//
// WHAT MAKES THIS NON-VACUOUS. `files_absent` read « Ses fichiers ont disparu du disque de qBittorrent » for
// every closure, so an arrival no torrent ever carried — a folder put in the staging by hand — told the operator
// about a client it never touched. The same closure on a torrent's card keeps its sentence.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { closureMarkup } from "./closure-markup";

const CLOSURE = { reason: "files_absent", at: 1, winner: null } as Parameters<typeof closureMarkup>[0];

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the closure of a vanished folder", () => {
  it("names the folder, not qBittorrent, for an arrival dropped by hand", () => {
    const words = closureMarkup(CLOSURE, { droppedByHand: true });
    expect(words).toContain(i18next.t("surfaces.card.closure.folder_gone"));
    expect(words).not.toContain("qBittorrent");
  });

  it("keeps the torrent's sentence for a card a torrent carries", () => {
    expect(closureMarkup(CLOSURE, { droppedByHand: false })).toContain(i18next.t("surfaces.card.closure.files_absent"));
    expect(closureMarkup(CLOSURE)).toContain(i18next.t("surfaces.card.closure.files_absent"));
  });

  it("leaves the other closures of a dropped folder as they read", () => {
    const superseded = { reason: "superseded", at: 1, winner: "Newer.2160p" } as Parameters<typeof closureMarkup>[0];
    expect(closureMarkup(superseded, { droppedByHand: true })).toContain("Newer.");
  });
});
