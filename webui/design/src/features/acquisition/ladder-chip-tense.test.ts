// The acquisition card's ladder chip names its current rung in the present while the rung is not done —
// to run, running, waiting, blocked or set aside (« étape 5 sur 8 · copie dans la zone de tri »,
// « étape 6 sur 8 · identification », blocked) — and in the past once it is done (« copié dans la zone de
// tri », « rangé dans la médiathèque »): operator, 2026-12-12, ruling A of row 415, both parts. The
// names themselves say what happens (operator, 2026-12-23, answer A of row 867).
//
// WHAT MAKES THIS NON-VACUOUS. The card is rendered, not its helpers, and the chip's words are read from
// the markup it draws: before the fix the chip read « arrivé » whatever the rung's state, and the figure read
// « 5 sur 8 » with no « étape » before it.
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
    expect(chipOf(cardAt(4, "now"))).toBe("copie dans la zone de tri"); // french-ok: the rendered words
    expect(chipOf(cardAt(6, "now"))).toBe("rangement dans la médiathèque"); // french-ok: the rendered words
  });

  it("says « étape » before its figure, then the rung being done", () => {
    const markup = mediumCardMarkup(cardAt(4, "now"));
    const state = markup.replace(/<[^>]*>/g, "|").split("|").filter(Boolean);
    expect(state.slice(state.indexOf("étape 5 sur 8"), state.indexOf("étape 5 sur 8") + 2)) // french-ok: the rendered words
      .toEqual(["étape 5 sur 8", "copie dans la zone de tri"]); // french-ok: the rendered words
  });

  // THE FIGURE IS DRAWN AT THE STRIP'S END AND SAID BEFORE THE RUNG (auditor, 2026-12-24, option A of
  // row 867's R47 red): the state line holds the chip and, hidden from sight, the figure a screen reader
  // hears first; the drawn figure stands beside the dots it counts, hidden from a screen reader.
  it("draws « étape 5 sur 8 » beside the strip, and says it before the rung", () => {
    const markup = mediumCardMarkup(cardAt(4, "now"));
    // No DOM in this suite: the markup is read as text, in document order.
    const row = markup.slice(markup.indexOf('data-part="card/strip-row"'));
    expect(row.indexOf('data-part="card/strip"')).toBeLessThan(row.indexOf('class="frac'));
    const figure = "étape 5 sur 8"; // french-ok: the rendered words
    expect(row).toMatch(new RegExp(`<span class="frac[^"]*" aria-hidden="true">${figure}</span></span>`));
    const said = markup.indexOf(`data-part="card/figure-said">${figure}<`);
    const chip = markup.indexOf('data-part="chip"');
    expect(said).toBeGreaterThan(-1);
    expect(said).toBeLessThan(chip);
    expect(chip).toBeLessThan(markup.indexOf('data-part="card/strip-row"'));
    expect(markup.match(/class="frac/g)).toHaveLength(1);
  });

  it("names a rung stopped, waiting or set aside in the present too: only a finished rung is past", () => {
    for (const [done, state, rung] of [[5, "blocked", "identified"], [4, "blocked", "arrived"], [6, "aside", "shelved"]] as const) {
      expect(chipOf(cardAt(done, state))).toBe(i18next.t(`surfaces.ladder.rungsInProgress.${rung}`));
    }
  });

  it("says a request no pass has taken yet waits for a search, as its sheet does, never that one runs", () => {
    const waits = "en attente d'une recherche"; // french-ok: the rendered words
    expect(chipOf(cardAt(1, "pending"))).toBe(waits);
    expect(chipOf(cardAt(1, "now"))).toBe(i18next.t("surfaces.ladder.rungsInProgress.searched"));
  });

  it.each(["pending", "waiting"] as const)("says a finished download not taken up yet waits for its copy (%s)", (state) => {
    expect(chipOf(cardAt(4, state))).toBe("en attente de copie"); // french-ok: the rendered words
    expect(chipOf(cardAt(4, "now"))).toBe(i18next.t("surfaces.ladder.rungsInProgress.arrived"));
  });

  // A DOWNLOAD THE TRIAGE LEAVES ALONE IS NOT BEING COPIED (preprod reading of 2026-12-26, the « Avatar 5 » card):
  // the chip read « copie dans la zone de tri » under the sentence saying it will not be filed, while the card's own
  // panel read « torrent gardé pour le partage seul ».
  it.each(["kept_for_seeding", "not_own"])("says the triage's reason %s, as the card's panel does", (reason) => {
    const card = cardAt(4, "waiting");
    card.ladder![4] = { ...card.ladder![4], reason } as NonNullable<MediumCard["ladder"]>[number];
    expect(chipOf(card)).toBe(i18next.t(`surfaces.ladder.causeShort.${reason}`));
    expect(chipOf(card)).not.toBe(i18next.t("surfaces.ladder.rungsInProgress.arrived"));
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
