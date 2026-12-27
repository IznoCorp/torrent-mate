// A download complete that the arrival watch will never take: what its card, « À traiter » and the film's sheet say.
//
// WHAT MAKES THIS NON-VACUOUS. Seen on the preprod (the film « Avatar 5 »): the wanted row grabbed, the download
// complete, its torrent marked for seeding only, no journey. Its card read « étape 5 sur 8 » with no reason, then stood
// on no screen at all, and the film's sheet offered « Ajouter » again. Each leg reads the RENDERED words against the
// catalogue's own:
// - a card whose « arrivé » waits on the triage and says no reason, or a bare key, fails the card's leg;
// - a card « À traiter » files under « À résoudre », which offers an identity pick with no folder behind it, fails
//   the cause's leg;
// - a sheet that says « en cours » of a download that will never be filed fails the sheet's legs.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import en from "../../i18n/en.json";
import type { QueueCard } from "../../lib/engine-queue";
import { inFlightCards, leftByTheTriage, todoCards } from "../../lib/arrival-slots";
import { acquisitionStanding } from "../../lib/film-request";
import { mediumCardMarkup, type MediumCard } from "./card-markup";
import { causeOf, stoppedAt } from "./todo-order";
import { MediaDetails } from "../media/media-details";
import { MediaLibraryFacts } from "../media/media-library-facts";

vi.mock("../media/season-list", () => ({ SeasonList: () => null }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));

const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];
const COMPLETED = 1_700_000_900;

/**
 * The ladder of a download complete the triage leaves alone.
 *
 * @param reason The triage's reason.
 * @returns The rungs, « arrivé » waiting for a hand.
 */
function ladderOf(reason: string): QueueCard["ladder"] {
  return RUNGS.map((rung, index) => {
    if (index < 4) return { rung, state: "done", at: index === 3 ? COMPLETED : 10 };
    if (index === 4) return { rung, state: "waiting", at: null, reason, resumes: "hand", blockedSince: COMPLETED };
    return { rung, state: "pending", at: null };
  }) as QueueCard["ladder"];
}

/**
 * The card of a film downloaded and never taken.
 *
 * @param reason The triage's reason.
 * @returns The card, as the queue serves it.
 */
function cardOf(reason: string): QueueCard {
  return {
    title: "Glass Harbour", secondaryLine: "", kind: "movie", ids: { tmdb: 9001 }, poster: null,
    journeyId: null, acquisitionId: 7, ladder: ladderOf(reason),
  } as unknown as QueueCard;
}

/** The words a markup draws, tags out. */
const words = (html: string): string => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/[ \n]+/g, " ");

/** The markup of a component, French. */
function markup(element: ReturnType<typeof createElement>): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, element));
}

describe.each(["kept_for_seeding", "not_own"] as const)("a download complete the triage leaves alone (%s)", (reason) => {
  const card = cardOf(reason);

  it("is a card of « À traiter », never of « En cours »", () => {
    const queue = { blocked: [card], arrivals: [], inFlight: [] };
    expect(todoCards(queue)).toEqual([card]);
    expect(inFlightCards(queue)).toEqual([]);
    expect(leftByTheTriage(card)).toBe(true);
  });

  it("says why on its card, in the catalogue's own words", () => {
    void i18next.changeLanguage("fr");
    const said = words(mediumCardMarkup(card as unknown as MediumCard));
    expect(said).toContain(fr.surfaces.ladder.reasons[reason]);
    expect(said).not.toContain("surfaces.ladder");
  });

  it("has its words in both catalogues", () => {
    expect(fr.surfaces.ladder.reasons[reason]).toBeTruthy();
    expect(en.surfaces.ladder.reasons[reason]).toBeTruthy();
  });

  it("is read, never resolved: no identity pick stands behind it", () => {
    expect(causeOf(card)).toBe("closed");
    expect(stoppedAt(card)).toBe(COMPLETED);
  });
});

describe("a card still on its way", () => {
  it("is not left by the triage", () => {
    const moving = { ...cardOf("kept_for_seeding"), ladder: RUNGS.map((rung, index) => (
      { rung, state: index < 3 ? "done" : index === 3 ? "now" : "pending", at: null })) } as unknown as QueueCard;
    expect(leftByTheTriage(moving)).toBe(false);
  });
});

describe("the sheet of a film downloaded and never taken", () => {
  const facts = {
    sheet: { kind: "movie", title: "Glass Harbour", year: 2031, owned: false, ids: { tmdb: 9001 } },
    isFilm: true, owns: false, ownershipKnown: true, inFlight: false, followed: false, standing: "inactive",
    followTitle: "Glass Harbour", seasons: [], owned: undefined, offCatalogue: {}, own: 0, aired: 0, pct: null,
    catalog: [], title: "Glass Harbour", seasonsInFlight: false, seasonsFailed: false, failed: false,
    sheetInFlight: false, files: undefined,
  } as unknown as Parameters<typeof MediaLibraryFacts>[0];
  const acts = {
    title: "Glass Harbour", isFilm: true, owns: false, followed: false, standing: "inactive" as const,
    prov: { tmdb: 9001 }, inFlight: false, identified: true, metadataRefreshedAt: null,
  };

  it("says it is downloaded and not filed, never « en cours »", () => {
    const said = words(markup(createElement(MediaLibraryFacts, {
      ...facts, acquiring: true, requestStanding: acquisitionStanding(cardOf("kept_for_seeding")),
    })));
    expect(said).toContain(fr.screens.media.acquisitionNotFiled);
    expect(said).not.toContain(` ${fr.screens.media.acquisitionInFlight} `);
  });

  it("leads to its card to read why, never « Ajouter » nor « en cours »", () => {
    const html = markup(createElement(MediaDetails,
      { ...acts, acquiring: true, acquisitionLeft: true, acquisitionPanel: "journey:acquisition:7" }));
    expect(html).toContain('data-panel="journey:acquisition:7"');
    expect(html).not.toContain("data-follow=");
    expect(words(html)).toContain(fr.screens.media.seeAcquisitionNotFiled);
    expect(words(html)).not.toContain(fr.screens.media.seeAcquisition);
  });
});
