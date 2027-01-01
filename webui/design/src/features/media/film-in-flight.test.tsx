// A film whose acquisition is in flight says so on its sheet, once, with the way to its card.
//
// WHAT MAKES THIS NON-VACUOUS. A film added then un-followed while its download runs has no follow and is not
// in the library: the sheet printed « Dans votre médiathèque non », « Suivi inactif » twice (the library block
// and « Informations ») and offered « Ajouter » over the running acquisition. The film's live card is read from
// the queue by the medium's key, as the season rows read theirs.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { liveCardOf } from "../../lib/film-request";
import { MediaDetails } from "./media-details";
import { MediaLibraryFacts } from "./media-library-facts";
import type { AcquisitionQueue } from "../../lib/queue";

vi.mock("./season-list", () => ({ SeasonList: () => null }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));

type FactsProps = Parameters<typeof MediaLibraryFacts>[0];

const FILM: FactsProps = {
  sheet: { kind: "movie", title: "Nosferatu", year: 1922, owned: false, ids: { tmdb: 653 } } as unknown as FactsProps["sheet"],
  isFilm: true, owns: false, ownershipKnown: true, inFlight: false, followed: false, standing: "inactive",
  followTitle: "Nosferatu", seasons: [], owned: undefined, offCatalogue: {}, own: 0, aired: 0, pct: null, catalog: [],
  title: "Nosferatu", seasonsInFlight: false, seasonsFailed: false, failed: false, sheetInFlight: false,
  files: undefined,
};

/** The markup of a component, French. */
function markup(element: ReturnType<typeof createElement>): string {
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, element));
}

/** The text of a markup, tags gone. */
const words = (html: string): string => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

/** A queue holding one live card. */
const queueOf = (card: Record<string, unknown>): AcquisitionQueue =>
  ({ takeable: [], blocked: [], inFlight: [card], arrivals: [], outages: [] }) as unknown as AcquisitionQueue;

describe("a film's live card", () => {
  it("is found by the medium's provider id when its title is the release's", () => {
    const card = { title: "Nosferatu.1922.MULTi.1080p", ids: { tmdb: 653 }, journeyId: "j-1", ladder: [] };
    expect(liveCardOf(queueOf(card), { title: "Nosferatu", kind: "movie", ids: { tmdb: "653" } })?.journeyId).toBe("j-1");
  });

  it("is none for another medium", () => {
    const card = { title: "Dracula", ids: { tmdb: 138 }, journeyId: "j-2", ladder: [] };
    expect(liveCardOf(queueOf(card), { title: "Nosferatu", kind: "movie", ids: { tmdb: 653 } })).toBeNull();
  });

  it("is never a series' card: a provider numbers films and series apart, and two media share a title", () => {
    const sameNumber = { title: "Nosferatu: The Series", kind: "show", ids: { tmdb: 653 }, journeyId: "j-3", ladder: [] };
    const sameTitle = { title: "Nosferatu", kind: "show", ids: { tmdb: 9001 }, journeyId: "j-4", ladder: [] };
    expect(liveCardOf(queueOf(sameNumber), { title: "Nosferatu", kind: "movie", ids: { tmdb: 653 } })).toBeNull();
    expect(liveCardOf(queueOf(sameTitle), { title: "Nosferatu", kind: "movie", ids: { tmdb: 653 } })).toBeNull();
  });

  it("is a card nothing says the kind of, and a film's", () => {
    const unsaid = { title: "Nosferatu", kind: null, ids: { tmdb: 653 }, journeyId: "j-5", ladder: [] };
    const film = { title: "Nosferatu.1922", kind: "movie", ids: { tmdb: 653 }, journeyId: "j-6", ladder: [] };
    expect(liveCardOf(queueOf(unsaid), { title: "Nosferatu", kind: "movie", ids: { tmdb: 653 } })?.journeyId).toBe("j-5");
    expect(liveCardOf(queueOf(film), { title: "Nosferatu", kind: "movie", ids: { tmdb: 653 } })?.journeyId).toBe("j-6");
  });
});

describe("the library block of a film not held", () => {
  it("prints « Suivi » nowhere: the « Informations » block says it once", () => {
    expect(words(markup(createElement(MediaLibraryFacts, FILM)))).not.toContain(` ${fr.screens.media.follow} `);
  });

  it("says the acquisition is in flight", () => {
    const text = words(markup(createElement(MediaLibraryFacts, { ...FILM, acquiring: true })));
    expect(text).toContain(fr.screens.media.acquisitionInFlight);
  });
});

describe("the acts of a film whose acquisition is in flight", () => {
  const base = {
    title: "Nosferatu", isFilm: true, owns: false, followed: false, standing: "inactive" as const,
    prov: { tmdb: 653 }, inFlight: false, identified: true, metadataRefreshedAt: null,
  };

  it("offers the way to its card, never « Ajouter »", () => {
    const html = markup(createElement(MediaDetails, { ...base, acquiring: true, acquisitionPanel: "journey:j-1" }));
    expect(html).toContain('data-panel="journey:j-1"');
    expect(html).not.toContain("data-follow=");
    expect(words(html)).toContain(fr.screens.media.seeAcquisition);
  });

  // ITS REQUEST BROUGHT ANOTHER FILM, corrected since, and may still stand: « Ajouté » offered nothing over a film sought by nobody.
  it.each([true, false])("searches again a film another one came for (its follow standing: %s)", (followed) => {
    const html = markup(createElement(MediaDetails, { ...base, followed, answeredBy: "Quiet Quay (2019)" }));
    expect(html).toContain('data-follow="Nosferatu"');
    expect(words(html)).toContain(fr.screens.media.askAgain);
    expect(words(html)).not.toContain(fr.screens.media.added);
  });

  it("keeps « Ajouter » when nothing is in flight", () => {
    expect(markup(createElement(MediaDetails, base))).toContain("data-follow=");
  });
});
