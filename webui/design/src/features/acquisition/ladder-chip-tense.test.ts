// The acquisition card's ladder chip names its current rung in the present while the rung has not
// run yet or is running (« 5 sur 8 · arrive », « 7 sur 8 · rangement ») and in the past once it is done
// (« arrivé », « rangé ») — operator, 2026-12-12, ruling A of row 415.
//
// WHAT MAKES THIS NON-VACUOUS. The card is rendered, not its helpers, and the chip's words are read from
// the markup it draws: before the fix the chip read « arrivé » whatever the rung's state.
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { mediumCardMarkup, type MediumCard } from "./card-markup";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/**
 * A card whose ladder has passed the first `done` rungs and stands on the next one in `state`.
 *
 * @param done How many rungs are passed.
 * @param state The state of the rung after them.
 * @returns The card.
 */
function cardAt(done: number, state: string): MediumCard {
  return {
    title: "Silo",
    ladder: KEYS.map((rung, index) => ({
      rung, state: index < done ? "done" : index === done ? state : "pending",
    })) as MediumCard["ladder"],
  };
}

/**
 * The chip's words and the figure of a card.
 *
 * @param card The card.
 * @returns The chip's text, and the card's markup.
 */
function chipOf(card: MediumCard): string {
  const markup = mediumCardMarkup(card);
  return /data-part="chip"[^>]*>([^<]*)</.exec(markup)?.[1] ?? "";
}

describe("the ladder chip's tense", () => {
  beforeAll(async () => {
    await i18next.changeLanguage("fr");
  });

  it("names a rung to run, or running, in the present", () => {
    expect(chipOf(cardAt(4, "pending"))).toBe("arrive");
    expect(chipOf(cardAt(6, "now"))).toBe("rangement");
  });

  it("keeps the past-tense name of a rung stopped or waiting, neither running nor finished", () => {
    expect(chipOf(cardAt(5, "blocked"))).toBe(i18next.t("surfaces.ladder.rungs.identified"));
    expect(chipOf(cardAt(7, "waiting"))).toBe(i18next.t("surfaces.ladder.rungs.verified"));
  });

  it("names a finished rung in the past", () => {
    expect(chipOf(cardAt(8, "done"))).toBe(i18next.t("surfaces.ladder.rungs.verified"));
  });

  it("has a present form for every rung, in French and in English", async () => {
    for (const language of ["fr", "en"]) {
      await i18next.changeLanguage(language);
      for (const rung of KEYS) {
        expect(i18next.exists(`surfaces.ladder.rungsInProgress.${rung}`)).toBe(true);
      }
    }
    await i18next.changeLanguage("fr");
  });
});
