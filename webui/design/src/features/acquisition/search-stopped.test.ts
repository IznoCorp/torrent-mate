// A card promises no next search where the environment schedules none.
//
// The rehearsal's screen reading (finding 4): a card of « À traiter » read « Cherché, des releases existent, aucune
// ne passe le profil — prochaine recherche à la prochaine passe. » while « Suivis » said « Recherche automatique :
// arrêtée ». The row's due date had passed, so the card promised the pass — and no pass is scheduled.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, onSchedule, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
// A due date already passed: the pass takes the row at its next fire.
const DUE = Math.floor(Date.now() / 1000) - 3600;

/** A card whose search concluded with nothing to grab, due again at the next pass. */
function searched(extra: Partial<MediumCard> = {}): MediumCard {
  return {
    title: "An Invented Title",
    ladder: KEYS.map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending" })) as MediumCard["ladder"],
    foundNothing: true,
    nextSearchAt: DUE,
    ...extra,
  };
}

describe("a searched card, by whether a search is scheduled", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("promises the next pass while the scheduler names a next fire", () => {
    const markup = mediumCardMarkup(onSchedule(searched(), "2026-12-24T03:40:00+01:00"));
    expect(markup).toContain(i18next.t("surfaces.card.searchVerdictDue"));
  });

  it("still promises it while the scheduler's answer is unread: nothing says the schedule is stopped", () => {
    expect(mediumCardMarkup(onSchedule(searched(), undefined))).toContain(i18next.t("surfaces.card.searchVerdictDue"));
  });

  it("says the verdict alone once the scheduler says no search is scheduled", () => {
    const markup = mediumCardMarkup(onSchedule(searched(), null));
    expect(markup).toContain(i18next.t("surfaces.card.searchVerdictBare"));
    expect(markup).not.toContain(i18next.t("surfaces.card.searchVerdictDue"));
  });

  it("does the same for releases his profile rejects, and for a day still to come", () => {
    const filtered = mediumCardMarkup(onSchedule(searched({ allFiltered: true }), null));
    expect(filtered).toContain(i18next.t("surfaces.card.searchFilteredBare"));
    expect(filtered).not.toContain(i18next.t("surfaces.card.searchFilteredDue"));
    const later = mediumCardMarkup(onSchedule(searched({ nextSearchAt: DUE + 30 * 24 * 3600 }), null));
    expect(later).toContain(i18next.t("surfaces.card.searchVerdictBare"));
  });
});
