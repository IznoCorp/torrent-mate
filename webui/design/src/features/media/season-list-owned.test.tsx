// No « Récupérer la saison N » for a season the library holds whole (row 409: The Rookie, D9).
//
// WHAT MAKES THIS NON-VACUOUS. The filed show's library row has no catalogue yet, so
// what aired is unknown (« 18/? »), while the provider's season summary counts 18
// episodes and the library holds all 18. Read as « incomplete because unknown », every
// season offered the take: a press would grab a season already filed, spending ratio.
// A season holding fewer than the provider counts still offers it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";

vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
// THE ACCOUNT MAY TAKE A SEASON: only the season's own fullness can withhold the act.
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));

const EIGHTEEN = Array.from({ length: 18 }, (unused, index) => index + 1);

/**
 * The season-take buttons the list draws for one owned season of 18 provider episodes.
 *
 * @param held The episode numbers the library holds of it.
 * @returns The seasons offered a take.
 */
async function offeredTakes(held: number[]): Promise<string[]> {
  const { SeasonList } = await import("./season-list");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(SeasonList, {
        followed: false,
        followTitle: "The Rookie Le Flic de Los Angeles", // french-ok: a media title
        title: "The Rookie Le Flic de Los Angeles", // french-ok: a media title
        // THE SHEET'S IDENTITY, which the season take is addressed by (served-state P1): without one it is not offered.
        sheet: { kind: "show", ids: { tvdb: 1 }, seasons: [{ number: 8, episodes: 18, airDate: null }], episodes: {} },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        // WHAT AIRED IS UNKNOWN: the library row has no catalogue.
        seasons: [[8, null, held.length]],
        owned: { "8": held },
        offCatalogue: {},
        owns: true,
        catalog: [{ number: 8, episodes: 18, airDate: null }],
      }),
    ),
  );
  return [...html.matchAll(/data-grab-season="([^"]*)"/g)].map((match) => match[1]);
}

/** The states drawn of a held season of two aired episodes, with the numbers the library holds of the show. */
async function statesOf(owned: Record<string, number[]> | undefined, pending = false): Promise<string[]> {
  const { SeasonList } = await import("./season-list");
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SeasonList, {
    followed: false, followTitle: "Show", title: "Show",
    sheet: {
      kind: "show", ids: { tvdb: 1 }, seasons: [{ number: 1, episodes: 2, airDate: null }],
      episodes: { "1": [1, 2].map((number) => ({ number, title: null, airDate: "1959-10-02" })) },
    },
    sheetInFlight: false, failed: false, ownershipKnown: true, seasons: [[1, 2, 0]], owned, offCatalogue: {},
    missing: { "1": [1, 2] }, owns: true, catalog: [{ number: 1, episodes: 2, airDate: null }], servedPending: pending,
  })));
  return [...html.matchAll(/data-part="episode\/row" data-state="([^"]*)"/g)].map((match) => match[1]!);
}

describe("SeasonList's episodes of a held show none of whose files is an episode", () => {
  it("says what is missing as it says it in a season of a show that holds others", async () => {
    // The same state in the same word: « non vérifié » promised a check nobody makes.
    expect(await statesOf({})).toEqual(["to_grab", "to_grab"]);
    expect(await statesOf({ "2": [1] })).toEqual(["to_grab", "to_grab"]);
  });

  it("claims nothing while the held numbers or the follow's states are not read", async () => {
    expect(await statesOf(undefined)).toEqual(["unverified", "unverified"]);
    expect(await statesOf({}, true)).toEqual(["unverified", "unverified"]);
  });
});

describe("SeasonList's season take on an owned show whose aired count is unknown", () => {
  it("offers no take for a season holding every episode the provider counts", async () => {
    expect(await offeredTakes(EIGHTEEN)).toEqual([]);
  });

  it("still offers it for a season holding fewer", async () => {
    expect(await offeredTakes(EIGHTEEN.slice(0, 10))).toEqual(["The Rookie Le Flic de Los Angeles|8"]); // french-ok: a media title
  });

  // AN EPISODE THE CATALOGUE DOES NOT LIST FILLS NO HOLE: 1–17 and 19 of 18 listed lacks the 18th.
  it("still offers it when a held number lies past the provider's count", async () => {
    expect(await offeredTakes([...EIGHTEEN.slice(0, 17), 19])).toEqual(["The Rookie Le Flic de Los Angeles|8"]); // french-ok: a media title
  });
});

describe("what opens an episode's panel, on its row", () => {
  it("is drawn on the episodes the library holds, and on no other", async () => {
    const { SeasonList } = await import("./season-list");
    const { EpisodeOpening } = await import("./episode-row");
    const act = (season: number, episode: number) => createElement("button", { "data-triangle": `${season}.${episode}` });
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
      createElement(EpisodeOpening.Provider, { value: act }, createElement(SeasonList, {
        followed: false, followTitle: "Show", title: "Show",
        sheet: {
          kind: "show", ids: { tvdb: 1 }, seasons: [{ number: 1, episodes: 2, airDate: null }],
          episodes: { "1": [1, 2].map((number) => ({ number, title: null, airDate: "1959-10-02" })) },
        },
        sheetInFlight: false, failed: false, ownershipKnown: true, seasons: [[1, 2, 1]], owned: { "1": [2] },
        offCatalogue: {}, missing: { "1": [1] }, owns: true, catalog: [{ number: 1, episodes: 2, airDate: null }],
      }))));
    expect([...html.matchAll(/data-triangle="([^"]*)"/g)].map((match) => match[1])).toEqual(["1.2"]);
  });
});
