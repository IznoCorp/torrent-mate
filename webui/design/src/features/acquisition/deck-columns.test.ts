// Découvrir's deck card on a desktop: the poster, and beside it what the medium's sheet says (ruling 6A, 2027-01-01).
//
// WHAT IS COUNTED HERE IS WHAT THE DECK ASKS OF THE SERVER: the sheet of the card on top and of the next one, through
// the sheet's own query and cache — never one per card of the deck.
import { QueriesObserver, QueryClient } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Schemas } from "../../lib/contract-schemas";

const asked: string[] = [];
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  read: async (path: string) => {
    asked.push(path);
    return { title: path };
  },
}));
vi.hoisted(() => {
  vi.stubGlobal("window", { addEventListener: () => undefined });
});

const { deckCard } = await import("./discover-cards");
const { DeckActs, DeckColumn, sheetReads } = await import("./deck-columns");
const { deckColumnRead, deckPoster, deckScroll } = await import("./variants");

/**
 * A suggestion of the deck.
 *
 * @param number Its place, which also names it.
 * @returns The suggestion.
 */
function suggestion(number: number): Schemas["Suggestion"] {
  return {
    id: `movie:tmdb:${number}`,
    title: `Title ${number}`,
    year: 2020,
    kind: "movie",
    rating: 7.1,
    why: { code: "similar_to_owned", titles: ["Supergirl"], count: 4, season: null, airsOn: null },
    ids: { tmdb: number },
    poster: null,
    posterHighDefinition: null,
    standing: null,
  };
}

const deck = [1, 2, 3, 4, 5].map(suggestion);

/**
 * The slots a pile holds, by the depth of each one's card.
 *
 * @param cards The cards' numbers and depths.
 * @returns The slots.
 */
const pile = (cards: [number, string][]) =>
  cards.map(([number, depth]) => ({ node: {} as HTMLElement, id: `movie:tmdb:${number}`, depth }));

beforeEach(async () => {
  asked.length = 0;
  await i18next.changeLanguage("fr");
});

describe("what the deck asks for", () => {
  it("reads the sheet of the top card and of the next one, then one more for each card thrown", async () => {
    const client = new QueryClient();
    const observer = new QueriesObserver(client, []);
    const stop = observer.subscribe(() => undefined);
    const draw = async (cards: [number, string][]) => {
      observer.setQueries(sheetReads(pile(cards), deck).map((one) => one.query));
      await new Promise((done) => setTimeout(done, 0));
    };

    await draw([[3, "2"], [2, "1"], [1, "0"]]);
    expect(asked).toEqual(["/api/v1/media/tmdb/1?kind=movie", "/api/v1/media/tmdb/2?kind=movie"]);

    // THE CARD IN FLIGHT KEEPS WHAT IT HAD, and only the one that became next is asked for.
    await draw([[4, "2"], [3, "1"], [2, "0"], [1, "sortie"]]);
    expect(asked).toEqual([1, 2, 3].map((number) => `/api/v1/media/tmdb/${number}?kind=movie`));
    stop();
  });

  it("asks nothing where no column is drawn", () => {
    expect(sheetReads([], deck)).toEqual([]);
  });
});

describe("the card's markup", () => {
  it("scrolls the poster and the column's place as one, with no caption of its own", () => {
    const markup = deckCard(deck[0], 0, 0);
    expect(markup).toMatch(/data-part="deck\/scroll">\s*<a class="p /);
    expect(markup).toMatch(/<div class="[^"]*"[^>]*data-deck-facts="movie:tmdb:1"[^>]*data-verb-fence/);
    expect(markup).not.toContain('class="cap ');
    expect(markup).not.toContain("Recoupé");
  });
});

/**
 * The column of one card, drawn.
 *
 * @param over What differs from a film whose sheet has landed.
 * @returns The markup.
 */
function column(over: Record<string, unknown> = {}): string {
  return renderToStaticMarkup(createElement(DeckColumn, {
    suggestion: deck[0],
    sheet: { title: "Title 1", runtime: 77, genres: ["animation"] } as unknown as Schemas["MediaSheet"],
    pending: false,
    error: null,
    retry: () => undefined,
    depth: "0",
    about: () => createElement("p", null, "ABOUT"),
    ...over,
  }));
}

describe("the card's column", () => {
  it("says title, facts, genres, the sheet's parts, then why, and holds no act", () => {
    const markup = column().replace(/<span[^>]*>|<\/span>/g, "");
    const order = ["Title 1", "2020 · Film · 77 min · 7,1 sur TMDB", "Animation", "ABOUT", "Recoupé par"];
    const places = order.map((words) => markup.indexOf(words));
    expect(places).not.toContain(-1);
    expect(places).toEqual([...places].sort((left, right) => left - right));
    expect(markup).not.toMatch(/data-follow|data-deck-pass|data-deck-drop/);
  });

  // THE POSTER OPENS THE SHEET, THE REST THE PANEL (the operator, 2027-01-01), on this card as on every other.
  it("opens the panel from its words, never the sheet", () => {
    expect(column()).not.toContain("data-mediasheet");
    expect(column()).toMatch(/<button[^>]*data-panel="sug:movie:tmdb:1"[^>]*>Title 1</);
  });

  it("puts what is known at once above what the sheet brings, on a phone", () => {
    const markup = column();
    expect(markup).toMatch(/class="[^"]*order-3[^"]*"[^>]*>Recoupé/);
    expect(markup).toMatch(/class="[^"]*order-4[^"]*"[^>]*data-part="deck\/column-sheet-line"/);
    expect(markup).toMatch(/class="[^"]*order-5[^"]*"[^>]*data-part="deck\/column-read"/);
  });

  it("leaves the two swipes a mouse cannot make under the pile, on a desktop alone", () => {
    const acts = (top?: typeof deck[0]) => renderToStaticMarkup(createElement(DeckActs, { top }));
    expect(acts({ ...deck[0], id: "movie:tmdb:1" })).toMatch(/class="[^"]*\bhidden desk:flex\b.*data-deck-pass="movie:tmdb:1".*data-deck-drop="movie:tmdb:1"/);
    expect(acts()).toBe("");
  });

  it("draws nothing of what is not known", () => {
    const markup = column({
      suggestion: { ...deck[0], year: null, rating: null, ids: null },
      sheet: undefined,
    });
    expect(markup).toContain(">Film<");
    expect(markup).not.toContain("inconnu");
    expect(markup).not.toMatch(/\d min(?![-\w])/);
    expect(markup).not.toContain("data-mediasheet");
    expect(markup).not.toContain("data-skeleton");
  });

  it("is out of reach under the top card", () => {
    expect(column({ depth: "1" })).toContain("inert");
    expect(column()).not.toContain("inert");
  });

  it("says the sheet could not be read", () => {
    expect(column({ sheet: undefined, error: new Error("no") })).toContain('data-part="surface-error"');
  });
});

describe("a sheet that answered with nothing, on a phone", () => {
  const empty = { title: "Title 1", overview: null, genres: [], cast: [], directors: [], creators: [], trailerVideo: null };

  it("sits at the card's foot when it was known before the card came up", () => {
    expect(column({ sheet: empty, depth: "1" })).toContain('data-sunk=""');
  });

  it("stays where it is when the answer reaches the card already on top, or says something", () => {
    expect(column({ sheet: empty })).not.toContain('data-sunk=""');
    expect(column({ sheet: { ...empty, overview: "A story." }, depth: "1" })).not.toContain('data-sunk=""');
    expect(column({ sheet: undefined, pending: true, depth: "1" })).not.toContain('data-sunk=""');
  });
});

describe("the poster on a phone", () => {
  it("is held by its top, where its own title is", () => {
    expect(deckPoster()).toMatch(/\[&_img\]:object-top\b.*desk:\[&_img\]:object-center/);
  });
});

describe("a drag on the card", () => {
  // THE CARD'S VIEW SCROLLS, so the pile's own `touch-action` no longer reaches the finger: the browser asks the
  // nearest scroll container, and without its word it takes a sideways drag back and nothing is thrown.
  it("is the card's to the side and the browser's downwards, on the view and on the cast", () => {
    expect(deckScroll()).toContain("touch-pan-y");
    expect(deckColumnRead()).toContain("[&_[data-part=cast]]:[touch-action:pan-y]");
  });

  it("names the portraits with a selector the stylesheet can read", () => {
    expect(deckColumnRead()).toContain("[data-part='cast/avatar']");
    expect(deckColumnRead()).not.toContain("[data-part=cast/avatar]");
  });
});
