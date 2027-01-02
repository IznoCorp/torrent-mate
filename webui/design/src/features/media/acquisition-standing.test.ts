// A film's sheet says what its request is at, « en cours » only where something moves (played on dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The row said « en cours » whenever a card stood in the queue: over a film whose
// releases were all refused, over one waiting for a hand, over one not released yet.
import { beforeAll, describe, expect, it } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { acquisitionStanding } from "../../lib/film-request";

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** A film's card: so many rungs passed, the next one running or not. */
const card = (done: number, runs: boolean, extra: object = {}) => ({
  title: "LOLA", kind: "movie",
  ladder: KEYS.map((rung, at) => ({ rung, state: at < done ? "done" : at === done && runs ? "now" : "pending" })),
  ...extra,
}) as unknown as QueueCard;

const REFUSALS = { rawCount: 2, causes: [{ cause: "not_freeleech", count: 2 }], acceptedAudio: ["VF"], freeleechOnlyTrackers: ["c411"] };

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("what a film's sheet says of its request", () => {
  it.each([
    ["awaited, by its card", card(1, true, { releaseDate: "2027-03-15" }), undefined, "sort le 15 mars 2027, pas cherché avant", false], // french-ok: the rendered words, asserted
    ["awaited and paused, by its follow", null, { releaseDate: "2027-03-15" }, "sort le 15 mars 2027, pas cherché avant", false], // french-ok: the rendered words, asserted
    ["refused by a cost limit", card(2, false, { foundNothing: true, allFiltered: true, searchRefusals: REFUSALS }), undefined, "hors freeleech", false], // french-ok: the rendered words, asserted
    ["found nothing", card(2, false, { foundNothing: true }), undefined, "rien trouvé", false], // french-ok: the rendered words, asserted
    ["idle until the next pass", card(1, false), undefined, "en attente d'une recherche", false], // french-ok: the rendered words, asserted
    ["being searched", card(1, true), undefined, "en cours", true], // french-ok: the rendered words, asserted
    ["downloading", card(3, true), undefined, "en cours", true], // french-ok: the rendered words, asserted
    // LEFT THE CLIENT SHORT OF ITS END: nothing moves, whatever rung the card still stands on.
    ["removed from the client", card(3, true, { ladder: [{ rung: "downloading", state: "now", download: { state: "removed", progress: 0.4 } }] }), undefined, "retiré de qBittorrent", false], // french-ok: the rendered words, asserted
  ])("%s", (_name, held, follow, label, moving) => {
    expect(acquisitionStanding(held, follow)).toMatchObject({ label, moving });
  });

  it("says nothing where nothing is asked", () => {
    expect(acquisitionStanding(null, {})).toBeNull();
    expect(acquisitionStanding(null)).toBeNull();
  });
});
