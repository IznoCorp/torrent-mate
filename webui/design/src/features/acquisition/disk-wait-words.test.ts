// A journey waiting on a disk names it, says what is wrong with it, and says that it goes on alone.
//
// WHAT MAKES THIS NON-VACUOUS. The card is RENDERED from the wire's rung: before the disk was served, every absent
// library disk read « le disque où qBittorrent l'a téléchargé », which was another disk.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

/**
 * The words of a card whose filing waits, tags out.
 *
 * @param rung What the blocked rung serves beside its state.
 * @returns The words.
 */
function wordsOf(rung: Record<string, unknown>): string {
  const ladder = [
    { rung: "requested", state: "done", at: 1 },
    { rung: "shelved", state: "blocked", resumes: "auto", at: 2, ...rung },
  ] as unknown as MediumCard["ladder"];
  return mediumCardMarkup({ title: "An Invented Film", ladder }).replace(/<[^>]*>/g, " ").replace(/[ \n]+/g, " ");
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a card waiting on a disk", () => {
  for (const state of ["absent", "unreadable", "read_only"]) {
    it(`names the disk that is ${state}, and what lifts it`, () => {
      const words = wordsOf({ reason: "content_missing", disk: "disk_b", diskState: state });
      expect(words).toContain(i18next.t(`surfaces.ladder.diskReasons.${state}`, { disk: "disk_b", count: 1 }));
      expect(words).toContain(i18next.t(`surfaces.ladder.diskLifts.${state}`, { count: 1 }));
    });
  }

  it("names two absent disks in one sentence", () => {
    const words = wordsOf({ reason: "content_missing", disk: "disk_a, disk_b", diskState: "absent" });
    expect(words).toContain(i18next.t("surfaces.ladder.diskReasons.absent", { disk: "disk_a et disk_b", count: 2 }));
  });

  it("keeps the general sentence for a block that names no disk", () => {
    expect(wordsOf({ reason: "content_missing" })).toContain(i18next.t("surfaces.ladder.reasons.content_missing"));
  });
});

describe("a card waiting on the torrent client", () => {
  it("says a refused sign-in and a banned address each as what it is, and a silent client as silent", () => {
    const silent = i18next.t("surfaces.ladder.reasons.client_unreachable");
    for (const refusal of ["login", "banned"]) {
      const refused = wordsOf({ reason: "client_unreachable", clientRefusal: refusal });
      expect(refused).toContain(i18next.t(`surfaces.ladder.clientRefusals.${refusal}`));
      expect(refused).not.toContain(silent);
    }
    expect(wordsOf({ reason: "client_unreachable" })).toContain(silent);
  });
});
