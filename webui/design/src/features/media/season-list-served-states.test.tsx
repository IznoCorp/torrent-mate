// The media sheet's episode states are the SERVER's for a followed show (row 587, I-06).
//
// WHAT MAKES THIS NON-VACUOUS. The Dick Van Dyke Show: a season asked, searched seven times,
// nothing found, no episode row of its own. The sheet crossed the owned numbers itself and drew
// every missing episode « à récupérer »; the completeness read says `pending` for the searched
// season and `unverified` for the one nobody ever searched. The list must draw THAT.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import { servedEpisodeStates } from "./episode-states";
import type { FollowCompleteness } from "../../lib/season-rows";

vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));

const TITLE = "The Dick Van Dyke Show"; // french-ok: a media title

/** The completeness the server answers: season 1 searched (pending, one held), season 2 never searched. */
const ANSWER: FollowCompleteness = {
  followedId: "tvdb:77041",
  title: TITLE,
  kind: "show",
  source: "catalogue",
  providerCatalogEmpty: false,
  seasons: [
    {
      season: 1, total: 3, owned: 1, queued: 0, announced: 0,
      episodes: [
        { episode: 1, state: "in_library" },
        { episode: 2, state: "pending" },
        { episode: 3, state: "absorbed" },
      ],
    },
    { season: 2, total: 1, owned: 0, queued: 0, announced: 0, episodes: [{ episode: 1, state: "unverified" }] },
  ],
};

/**
 * The sheet's episode rows, as `[season, episode, state]`, for the show held up to episode 1 of season 1.
 *
 * @param served Whether the list is handed the server's states.
 * @param pending Whether the follow's completeness read is still out (or answered « unknown »).
 * @returns The rows the list draws.
 */
async function drawnStates(served: boolean, pending = false, medium: { owns: boolean; followed: boolean } = { owns: true, followed: true }): Promise<string[]> {
  const { SeasonList } = await import("./season-list");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(SeasonList, {
        followed: medium.followed,
        followTitle: TITLE,
        title: TITLE,
        sheet: {
          seasons: [{ number: 1, episodes: 3, airDate: null }, { number: 2, episodes: 1, airDate: null }],
          episodes: {
            "1": [1, 2, 3].map((number) => ({ number, title: null, airDate: "2020-01-01" })),
            "2": [{ number: 1, title: null, airDate: "2020-01-01" }],
          },
        },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        seasons: [[2, 1, 0], [1, 3, 1]],
        owned: medium.owns ? { "1": [1] } : {},
        offCatalogue: {},
        owns: medium.owns,
        catalog: [{ number: 1, episodes: 3, airDate: null }, { number: 2, episodes: 1, airDate: null }],
        servedStates: served ? servedEpisodeStates(ANSWER) : undefined,
        servedPending: pending,
      }),
    ),
  );
  return [...html.matchAll(/data-part="episode\/row" data-state="([^"]*)"/g)].map((match) => match[1]);
}

/**
 * The states drawn of a season held up to its first episode, the third one listed with no date.
 *
 * @param status Where the show stands at its provider.
 * @param missing The aired numbers the library lacks, as served.
 * @returns The rows' states.
 */
async function undatedStates(status: "continuing" | "ended" | null, missing: number[]): Promise<string[]> {
  const { SeasonList } = await import("./season-list");
  const episodes = [1, 2, 3].map((number) => ({ number, title: null, airDate: number === 3 ? null : "2020-01-01" }));
  const catalog = [{ number: 1, episodes: 3, airDate: "2020-01-01" }];
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SeasonList, {
    followed: false, followTitle: TITLE, title: TITLE, sheet: { status, seasons: catalog, episodes: { "1": episodes } },
    sheetInFlight: false, failed: false, ownershipKnown: true, seasons: [[1, missing.length + 1, 1]], owned: { "1": [1] },
    missing: { "1": missing }, offCatalogue: {}, owns: true, catalog,
  })));
  return [...html.matchAll(/data-part="episode\/row" data-state="([^"]*)"/g)].map((match) => match[1]);
}

describe("an episode the catalogue gives no date", () => {
  it("is announced in a show that runs, missing in one that is over, and claimed neither where nobody knows", async () => {
    expect(await undatedStates("continuing", [2])).toEqual(["in_library", "to_grab", "announced"]);
    expect(await undatedStates("ended", [2, 3])).toEqual(["in_library", "to_grab", "to_grab"]);
    expect(await undatedStates(null, [2])).toEqual(["in_library", "to_grab", "unverified"]);
  });
});

describe("SeasonList's episode states on a followed show", () => {
  it("draws the states the completeness read derived, not the ownership crossing", async () => {
    // Season 2 first (newest first), then season 1; `absorbed` is carried, so « en cours ».
    expect(await drawnStates(true)).toEqual(["unverified", "in_library", "pending", "acquiring"]);
  });

  it("keeps the ownership crossing for a medium whose completeness has not answered", async () => {
    expect(await drawnStates(false)).toEqual(["to_grab", "in_library", "to_grab", "to_grab"]);
  });

  it("draws no « à récupérer » while the completeness read of a followed show is out", async () => {
    // The ownership crossing would say `to_grab` of three episodes nobody has searched for:
    // held stays held, the rest is « non vérifié » until the server answers.
    expect(await drawnStates(false, true)).toEqual(["unverified", "in_library", "unverified", "unverified"]);
  });

  it("says of a show neither held nor followed that its aired episodes are not in the library", async () => {
    // « Non vérifié » promised a check nobody makes; of a show somebody follows it stays what the server says.
    expect(await drawnStates(false, false, { owns: false, followed: false })).toEqual(Array(4).fill("not_held"));
    expect(await drawnStates(false, true, { owns: false, followed: true })).toEqual(Array(4).fill("unverified"));
  });

  it("says an episode grabbed on a torrent kept for seeding only as its own state, never « en cours » (row 866)", () => {
    const kept: FollowCompleteness = { ...ANSWER, seasons: [{ ...ANSWER.seasons[0], episodes: [
      { episode: 1, state: "in_library" }, { episode: 2, state: "acquiring", kept: true }, { episode: 3, state: "acquiring" },
    ] }] };
    expect(servedEpisodeStates(kept)?.[1]).toEqual({ 1: "in_library", 2: "kept", 3: "acquiring" });
  });
});
