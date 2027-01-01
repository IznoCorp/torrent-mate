// A search that met releases and none of the season, the episode or the film asked never says « rien trouvé ».
//
// WHAT MAKES THIS NON-VACUOUS. A season whose search had met fifty-eight releases, every one a single episode, read
// « Cherché, rien trouvé. » on its card, « rien trouvé » on its chip, its season's row and its follow: a false
// sentence, kept only for a search the trackers answered with nothing. The sentences are written out, never read back
// from fr.json, so a key that drifts from them fails.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { components } from "../../contract/types";
import { nothingOnTrackers, outcomeSentence, refusalVerdict } from "../../lib/follow-outcome";
import type { Follow } from "./types";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { askLine, askSentence } from "./follow-vocabulary";
import { SeasonRequested } from "../media/season-requested";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));

type SearchRefusals = components["schemas"]["SearchRefusals"];

/** The words that must never stand over a search that met releases. */
const NOTHING = /rien trouvé/i; // french-ok: the words the test forbids

const KEYS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** What a season's search stores when every release it met is something else. */
const otherSeason: SearchRefusals = {
  rawCount: 58, causes: [{ cause: "not_the_season", count: 58 }], acceptedAudio: ["VF"],
};

/** What a search of before stored: the count, and no cause. */
const uncounted: SearchRefusals = { rawCount: 58, causes: [], acceptedAudio: ["VF"] };

/** The card of a row searched, whose search met releases and kept none. */
function card(searchRefusals: SearchRefusals): string {
  return mediumCardMarkup({
    title: "Invented Lighthouse",
    ladder: KEYS.map((rung, index) => ({ rung, state: index < 2 ? "done" : "pending" })) as MediumCard["ladder"],
    foundNothing: true,
    searchRefusals,
  }).replace(/<[^>]*>/g, "|").replace(/\u00a0/g, " ").replace(/&#x27;|&#39;/g, "'");
}

beforeAll(async () => {
  await i18next.changeLanguage("fr");
});

describe("a search that met releases, none of what was asked", () => {
  it("says how many, and that none is the season, the episode or, with no cause kept, that none was kept", () => {
    const said = (count: number, cause: "not_the_season" | "not_the_episode") =>
      refusalVerdict({ rawCount: count, causes: [{ cause, count }], acceptedAudio: [] }, i18next.t)?.replace(/\u00a0/g, " ");
    expect(said(58, "not_the_season")).toBe("saison complète introuvable pour l'instant ; les 58 résultats des trackers sont d'autres titres, d'autres saisons ou des épisodes seuls"); // french-ok: the sentence, asserted
    expect(said(1, "not_the_season")).toBe("saison complète introuvable pour l'instant ; le seul résultat des trackers est un autre titre, une autre saison ou un épisode seul"); // french-ok: the sentence, asserted
    expect(said(12, "not_the_episode")).toBe("12 trouvées, aucune n'est l'épisode demandé"); // french-ok: the sentence, asserted
    expect(said(1, "not_the_episode")).toBe("1 trouvée, ce n'est pas l'épisode demandé"); // french-ok: the sentence, asserted
    expect(refusalVerdict(uncounted, i18next.t)).toBe("58 trouvées, aucune retenue"); // french-ok: the sentence, asserted
  });

  it("says it on the queue's card, its chip included", () => {
    expect(card(otherSeason)).toContain("Cherché : saison complète introuvable pour l'instant ; les 58 résultats des trackers sont d'autres titres, d'autres saisons ou des épisodes seuls."); // french-ok: the sentence, asserted
    expect(card(otherSeason)).toContain("|rien qui corresponde|"); // french-ok: the chip, asserted
    expect(card(otherSeason)).not.toMatch(NOTHING);
    expect(card(uncounted)).toContain("Cherché : 58 trouvées, aucune retenue."); // french-ok: the sentence, asserted
    expect(card(uncounted)).not.toMatch(NOTHING);
  });

  it("keeps « rien trouvé » for a search the trackers answered with nothing", () => {
    expect(card({ rawCount: 0, causes: [], acceptedAudio: ["VF"] })).toMatch(NOTHING);
  });

  it("says it on the season's row", () => {
    const row = renderToStaticMarkup(createElement(SeasonRequested, {
      title: "Invented Lighthouse", season: 1,
      recovery: { asked: true, rung: "searched", foundNothing: true, searchRefusals: otherSeason } as never,
    }));
    expect(row).toContain("rien qui corresponde"); // french-ok: the row's word, asserted
    expect(row).not.toMatch(NOTHING);
  });

  it("counts the follow's asks that met releases apart from those that met none", () => {
    const counts = { foundNothing: 18, allFiltered: 0, inconclusive: 0, notSearched: 0 };
    expect(askLine({ ...counts, foundOthers: 18 })).toBe("18 en attente · rien qui corresponde"); // french-ok: the line, asserted
    expect(askLine({ ...counts, foundOthers: 3 })).toBe("18 en attente · 15 rien trouvé, 3 rien qui corresponde"); // french-ok: the line, asserted
  });

  it("says how many on the card of a follow with no catalogue, once: a waiting follow says it in its own sentence", () => {
    const follow = {
      askCounts: { foundNothing: 1, allFiltered: 0, inconclusive: 0, notSearched: 0, foundOthers: 1 },
      searchRefusals: { ...otherSeason, season: 1 },
    };
    const said = (status: string) => askSentence({ ...follow, status } as never, undefined)?.replace(/\u00a0/g, " ");
    // french-ok: the sentence, asserted
    expect(said("unverified")).toContain("Dernière recherche, S01 : saison complète introuvable pour l'instant ; les 58 résultats des trackers sont d'autres titres, d'autres saisons ou des épisodes seuls.");
    expect(said("pending")).not.toContain("58");
  });

  it("never says of the follow that the trackers hold nothing", () => {
    const follow = {
      searches: 3, askCounts: { foundNothing: 2, allFiltered: 0, inconclusive: 0, notSearched: 0, foundOthers: 1 },
    } as unknown as Follow;
    expect(nothingOnTrackers(follow)).toBe(false);
    // A row searched before its refusals were stored: the count alone says its search met something.
    expect(outcomeSentence(follow, i18next.t)).not.toMatch(NOTHING);
  });
});
