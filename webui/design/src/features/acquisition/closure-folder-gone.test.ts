// A closure says whose files went (row 529, D6 and review r1).
//
// WHAT MAKES THIS NON-VACUOUS. `files_absent` has two causes the server tells apart (`folderGone`): the torrent's
// content left the client's disk (the sentence names qBittorrent), or the medium's staging folder left the disk
// (the torrent is intact, and the sentence names the folder). The card is RENDERED, so a card that draws one
// sentence for both fails here, and so does a card that decides on what the arrival was (`droppedByHand`)
// rather than on what the server says went: a GRABBED release whose staging folder left is told the folder's
// words, and a dropped-by-hand one whose closure is not the folder's keeps the other.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { closureMarkup } from "./closure-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

type Closure = NonNullable<MediumCard["closure"]>;
const GONE: Closure = { reason: "files_absent", at: 1, winner: null, folderGone: true };
const CLIENT: Closure = { reason: "files_absent", at: 1, winner: null };

/** The words a closed card draws, tags out. */
function wordsOf(closure: Closure, extra: Partial<MediumCard> = {}): string {
  return mediumCardMarkup({ title: "Env100.Proof.S04", closure, ...extra }).replace(/<[^>]*>/g, " ");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the closure of a vanished folder", () => {
  it("names the folder, never qBittorrent, for the closure the server says is the folder's", () => {
    const words = closureMarkup(GONE);
    expect(words).toContain(i18next.t("surfaces.card.closure.folder_gone"));
    expect(words).not.toContain("qBittorrent");
  });

  it("says the library's folder left the library, and promises no journey back", () => {
    const words = closureMarkup({ ...GONE, libraryFolder: true });
    expect(words).toBe(i18next.t("surfaces.card.closure.library_folder_gone"));
    expect(words).not.toContain(i18next.t("surfaces.card.closure.reopens"));
  });

  it("keeps the client's sentence for a closure that is the torrent's content leaving", () => {
    expect(closureMarkup(CLIENT)).toContain(i18next.t("surfaces.card.closure.files_absent"));
  });

  it("leaves the other closures as they read", () => {
    const superseded: Closure = { reason: "superseded", at: 1, winner: "Newer.2160p" };
    expect(closureMarkup(superseded)).toContain("Newer.");
  });
});

describe("the card of a closed arrival", () => {
  it("draws the folder's sentence for a GRABBED release whose staging folder left", () => {
    const words = wordsOf(GONE, { droppedByHand: false });
    expect(words).toContain(i18next.t("surfaces.card.closure.folder_gone"));
    expect(words).not.toContain("qBittorrent");
  });

  it("draws the folder's sentence for a release dropped by hand whose folder left", () => {
    expect(wordsOf(GONE, { droppedByHand: true })).toContain(i18next.t("surfaces.card.closure.folder_gone"));
  });

  it("draws the client's sentence when the server does not say the folder left", () => {
    expect(wordsOf(CLIENT, { droppedByHand: false })).toContain(i18next.t("surfaces.card.closure.files_absent"));
    expect(wordsOf(CLIENT, { droppedByHand: true })).toContain(i18next.t("surfaces.card.closure.files_absent"));
  });
});
