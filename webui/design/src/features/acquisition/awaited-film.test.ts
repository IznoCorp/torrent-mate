// A film not released yet says its date and no search before it, paused or not, and is never « En vol » (dev, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. Asked for, it stood in « En vol » with « recherche sur les trackers · 2 sur 8 »; paused,
// it lost its date and promised the scheduler's next hour, which takes no paused follow.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { awaitsRelease } from "../../lib/arrival-slots";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { nextSearchSentence } from "./follow-vocabulary";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const DATE = "2027-03-15";
const FIRE = "2026-12-27T03:40:00";

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("a request for a film not released yet", () => {
  it("is told from one that moves, and from an undated film a search answered", () => {
    expect(awaitsRelease({ releaseDate: DATE })).toBe(true);
    expect(awaitsRelease({ releaseUndated: true })).toBe(true);
    expect(awaitsRelease({ releaseUndated: true, foundNothing: true })).toBe(false);
    expect(awaitsRelease({})).toBe(false);
  });

  it("wears its own chip and its date, with no rung of a ladder it has not started", () => {
    const ladder = ["requested", "searched", "grabbed"].map((rung, at) => ({ rung, state: at === 1 ? "now" : at < 1 ? "done" : "pending" }));
    const markup = mediumCardMarkup({ title: "LOLA", ladder, releaseDate: DATE } as unknown as MediumCard);
    expect(/data-part="chip"[^>]*>([^<]*)</.exec(markup)?.[1]).toBe("pas encore sorti"); // french-ok: the rendered word, asserted
    expect(markup).toContain("15 mars 2027"); // french-ok: the rendered date, asserted
    expect(markup).not.toContain(i18next.t("surfaces.ladder.rungsInProgress.searched"));
    expect(markup).not.toContain(i18next.t("surfaces.ladder.figure", { position: 2, count: 3 }));
  });
});

describe("a paused follow's next search", () => {
  it("says the film's date, and never the scheduler's hour", () => {
    expect(nextSearchSentence({ status: "disabled", releaseDate: DATE }, FIRE)).toContain("15 mars 2027"); // french-ok: the rendered date, asserted
  });

  it("says that nothing is searched while it is paused", () => {
    expect(nextSearchSentence({ status: "disabled" }, FIRE)).toBe("Aucune recherche pendant la pause."); // french-ok: the rendered sentence, asserted
  });
});

describe("a film announced with no date", () => {
  it("is promised no search, as one whose date is known", () => {
    expect(nextSearchSentence({ status: "announced", releaseUndated: true }, FIRE))
      .toBe(i18next.t("screens.acquisition.noSearchBeforeRelease"));
  });
});
