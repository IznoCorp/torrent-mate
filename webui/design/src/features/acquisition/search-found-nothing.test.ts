// A row whose search found nothing says its verdict and its own next search (row 585, I-01, I-02, I-08).
//
// WHAT MAKES THIS NON-VACUOUS. The card of such a row, drawn « En vol », read « 3 sur 8 · attrape » —
// the grab rung it had not reached, in the present — with no verdict and no date.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { timeOfDay } from "../../lib/clock";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
const DAY = 24 * 3600;

/**
 * The card of a row searched once with nothing found: asked and searched passed, the rest not reached.
 *
 * @param extra What the answer adds.
 * @returns The card.
 */
function searchedNothing(extra: Partial<MediumCard>): MediumCard {
  return {
    title: "Silo",
    ladder: KEYS.map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending" })) as MediumCard["ladder"],
    foundNothing: true,
    ...extra,
  };
}

/**
 * The words of a part of the card.
 *
 * @param markup The card's markup.
 * @param part The part's name.
 * @returns Its text.
 */
function partOf(markup: string, part: string): string {
  return new RegExp(`data-part="${part}"[^>]*>([^<]*)<`).exec(markup)?.[1] ?? "";
}

describe("a card whose search found nothing", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("stands on the search, says nothing was found, never the grab it has not reached", () => {
    const markup = mediumCardMarkup(searchedNothing({}));
    expect(partOf(markup, "chip")).toBe(i18next.t("surfaces.ladder.foundNothing"));
    expect(markup).toContain(i18next.t("surfaces.ladder.figure", { position: 2, count: 8 }));
    expect(markup).not.toContain(i18next.t("surfaces.ladder.rungsInProgress.grabbed"));
    // Nothing found is no success: the chip is neutral, never the green of a passed rung.
    expect(/data-part="chip" data-tone="([a-z]+)"/.exec(markup)?.[1]).toBe("neutral");
  });

  it("names the row's own next search day", () => {
    const at = Math.floor(Date.now() / 1000) + 5 * DAY;
    const markup = mediumCardMarkup(searchedNothing({ nextSearchAt: at }));
    expect(markup).toContain(i18next.t("surfaces.card.searchVerdict", { day: new Date(at * 1000).toLocaleDateString("fr", { day: "numeric", month: "long" }) }));
  });

  it("names the hour, never the day, when that search is today", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    try {
      vi.setSystemTime(new Date(2026, 11, 28, 9, 0));
      const at = Math.floor(new Date(2026, 11, 28, 15, 40).getTime() / 1000);
      const markup = mediumCardMarkup(searchedNothing({ nextSearchAt: at }));
      expect(markup).toContain(i18next.t("surfaces.card.searchVerdictToday", { time: timeOfDay(at) }));
      expect(markup).not.toContain("28");
      vi.setSystemTime(new Date(2026, 11, 27, 9, 0));
      expect(mediumCardMarkup(searchedNothing({ nextSearchAt: at }))).toContain("28");
    } finally {
      vi.useRealTimers();
    }
  });

  it("says the next search is the next pass once it is due", () => {
    const markup = mediumCardMarkup(searchedNothing({ nextSearchAt: Math.floor(Date.now() / 1000) - DAY }));
    expect(markup).toContain(i18next.t("surfaces.card.searchVerdictDue"));
  });
});
