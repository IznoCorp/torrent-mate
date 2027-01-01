// The follow panel's season cells wear the states the SERVER derived, as the media sheet draws them (row 611, § 13).
//
// WHAT MAKES THIS NON-VACUOUS. The Dick Van Dyke Show has one season row waiting on a torrent, so its follow reads
// `pending`; the panel spread that status over every cell it could not name itself, and painted the 128 episodes of
// S02–S05, which the server derives `unverified`, in the colour of « En attente de torrent » under a legend of two
// states. The completeness answer holds the truth; the cells and the legend read it.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import { completenessQuery, seasonsQuery, type FollowCompleteness } from "../../lib/season-rows";
import { mediaSheetQuery } from "../../lib/media-sheet";
import { queueKey } from "../../lib/queue";
import { FOLLOWS_KEY } from "../../lib/query-keys";
import { rendererFor } from "../../ui/panel/contract";

vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));

const TITLE = "The Dick Van Dyke Show";

/** The answer: season 1 holds one episode and waits on a torrent for another; season 2 was never verified. */
const COMPLETENESS: FollowCompleteness = {
  followedId: "tvdb:77041",
  title: TITLE,
  kind: "show",
  source: "catalogue",
  providerCatalogEmpty: false,
  seasons: [
    { season: 1, total: 3, owned: 1, queued: 1, announced: 0, episodes: [
      { episode: 1, state: "in_library" }, { episode: 2, state: "pending" }, { episode: 3, state: "unverified" },
    ] },
    { season: 2, total: 3, owned: 0, queued: 0, announced: 0, episodes: [
      { episode: 1, state: "unverified" }, { episode: 2, state: "unverified" }, { episode: 3, state: "unverified" },
    ] },
  ],
};

describe("The follow panel's seasons of a show whose follow waits on one torrent", () => {
  it("paints each cell with the state the server derived, and names only those in its legend", async () => {
    await import("./panel-seasons");
    const render = rendererFor("saisons");
    expect(render).not.toBeNull();
    const client = new QueryClient();
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, COMPLETENESS);
    const html = renderToStaticMarkup(
      createElement(
        QueryClientProvider,
        { client },
        render!({
          type: "saisons",
          follow: { title: TITLE, kind: "show", status: "pending", ids: { tvdb: 77041 } },
          seasons: [[2, 3, 0], [1, 3, 1]],
        }),
      ),
    );
    const cells = [...html.matchAll(/data-part="episode"[^>]*data-state="([^"]*)"/g)].map((match) => match[1]);
    // Season 2 first (the panel orders them newest first), then season 1.
    expect(cells).toEqual(["unverified", "unverified", "unverified", "in_library", "pending", "unverified"]);
    expect(html).toContain(i18next.t("screens.media.episodeState.unverified"));
    expect(html).toContain(i18next.t("screens.media.episodeState.pending"));
  });

  it("names no « En attente de torrent » when no cell waits on a torrent", async () => {
    await import("./panel-seasons");
    const render = rendererFor("saisons");
    const client = new QueryClient();
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, { ...COMPLETENESS, seasons: [COMPLETENESS.seasons[1]] });
    const html = renderToStaticMarkup(
      createElement(
        QueryClientProvider,
        { client },
        render!({
          type: "saisons",
          follow: { title: TITLE, kind: "show", status: "pending", ids: { tvdb: 77041 } },
          seasons: [[2, 3, 0]],
        }),
      ),
    );
    expect(html).not.toContain(i18next.t("screens.media.episodeState.pending"));
    expect(html).toContain(i18next.t("screens.media.episodeState.unverified"));
  });
});

// ITS PROVIDER LISTS ITS EPISODES NOW, which no search of ours ran for: one season asked once must not paint them all
// « en cours », nor offer each of them.
describe("the panel of a show neither held nor followed", () => {
  it("lists its episodes, claims none is on its way, and offers no season", async () => {
    await import("./panel-seasons");
    const client = new QueryClient();
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData(mediaSheetQuery("tvdb", "77041", "show").queryKey, { owned: false, episodes: {} } as never);
    client.setQueryData(seasonsQuery("tvdb", "77041", "show").queryKey, { seasons: [], owned: {}, aired: { 1: 2 }, tally: null, heldAired: {}, missing: {} } as never);
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, rendererFor("saisons")!({
      type: "saisons",
      follow: { title: TITLE, status: "acquiring", kind: "show", ids: { tvdb: 77041 } },
      seasons: [[1, 2, 0]],
    })));
    const cells = [...html.matchAll(/data-part="episode"[^>]*data-state="([^"]*)"/g)].map((match) => match[1]);
    expect(cells).toEqual(["not_held", "not_held"]);
    // THE LEGEND NAMES THE STATE DRAWN, and says what is true of it.
    expect(html).toContain(i18next.t("screens.media.episodeState.not_held"));
    expect(html).not.toContain(i18next.t("screens.media.episodeState.unverified"));
    expect(html).not.toContain("data-grab-season");
    expect(html).toContain(`2 ${i18next.t("screens.media.episodesShort")}`);
  });
});

// ITS CATALOGUE GIVES E03 NO DATE: to come while the show runs, aired once the server counts it missing.
describe("the follow panel's cell of an episode with no date", () => {
  it.each([
    ["continuing", [], ["in_library", "unverified", "announced"]],
    [null, [], ["in_library", "unverified", "unverified"]],
    ["ended", [2, 3], ["in_library", "unverified", "to_grab"]],
  ])("reads what is known of a show %s", async (status, missing, expected) => {
    await import("./panel-seasons");
    const client = new QueryClient();
    const episodes = [1, 2, 3].map((number) => ({ number, title: null, airDate: number === 3 ? null : "2002-01-01" }));
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData(mediaSheetQuery("tvdb", "77041", "show").queryKey, { owned: true, status, episodes: { "1": episodes } } as never);
    client.setQueryData(seasonsQuery("tvdb", "77041", "show").queryKey, {
      seasons: [], owned: { "1": [1] }, aired: { "1": 1 + missing.length }, tally: null, heldAired: { "1": 1 }, missing: { "1": missing },
    } as never);
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, { ...COMPLETENESS, seasons: [
      { ...COMPLETENESS.seasons[0], episodes: [{ episode: 1, state: "in_library" }, { episode: 2, state: "unverified" }] },
    ] });
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, rendererFor("saisons")!({
      type: "saisons", follow: { title: TITLE, kind: "show", status: "up_to_date", ids: { tvdb: 77041 } }, seasons: [[1, 3, 1]],
    })));
    const cells = [...html.matchAll(/data-part="episode"[^>]*data-state="([^"]*)"/g)].map((match) => match[1]);
    expect(cells).toEqual(expected);
    expect(html.includes(i18next.t("screens.media.episodeState.announced"))).toBe(status === "continuing");
  });
});

// THE QUEUE UNREAD, no season is told under way: « Récupérer la saison N » asked again for one that is.
describe("The follow panel's seasons while the queue could not be read", () => {
  const drawn = async (state: object | null) => {
    await import("./panel-seasons");
    const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false, staleTime: Infinity } } });
    if (state === null) client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    else client.getQueryCache().build(client, { queryKey: queueKey("") }).setState(state);
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, COMPLETENESS);
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, rendererFor("saisons")!({
      type: "saisons", follow: { title: TITLE, kind: "show", status: "pending", ids: { tvdb: 77041 }, requesters: [] },
      seasons: [[1, 3, 1]],
    })));
  };

  it.each([
    ["failed", { status: "error", error: new Error("down"), errorUpdateCount: 1 }],
    ["read again", { status: "pending", error: null, errorUpdateCount: 1, fetchStatus: "fetching" }],
  ])("says so and offers none (%s)", async (_, state) => {
    const html = await drawn(state);
    expect(html).not.toContain("data-grab-season=");
    expect(html).toContain(i18next.t("surfaces.error.lead", { subject: i18next.t("screens.media.requestsSubject") }));
  });

  it("offers the season that misses episodes once it is read", async () => {
    expect(await drawn(null)).toContain("data-grab-season=");
  });
});

// A SEASON JUST FILED, the panel still waiting for the slowest of its reads: its row crossed the count of its last
// drawing (none held) with a « coming » of now (none), and said the whole season missing (a copy, 2026-12-31).
describe("the row of a season filed since the panel was last drawn", () => {
  it("counts what is held from the answer that says nothing comes", async () => {
    await import("./panel-seasons");
    const client = new QueryClient();
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData(mediaSheetQuery("tvdb", "77041", "show").queryKey, { owned: true } as never);
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, {
      ...COMPLETENESS, seasons: [{ season: 1, total: 3, owned: 3, queued: 0, announced: 0, onItsWay: 0, episodes: [] }],
    } as never);
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, rendererFor("saisons")!({
      type: "saisons",
      follow: { title: TITLE, kind: "show", status: "acquiring", ids: { tvdb: 77041 } },
      seasons: [[1, 3, 0]],
    })));
    expect(html).toContain("3/3");
    expect(html).not.toContain('data-part="season/missing"');
  });
});

// ITS LAST SEASON FILED, A FINISHED SHOW LEAVES THE FOLLOWS under the panel somebody left open.
describe("the open panel of a show that has just left the follows", () => {
  it.each([
    ["still followed", true, ["unverified", "unverified", "unverified"]],
    ["left", false, ["in_library", "in_library", "in_library"]],
  ])("draws its seasons from the read that still moves: %s", async (_case, followed, expected) => {
    await import("./panel-seasons");
    const client = new QueryClient();
    const follow = { title: TITLE, kind: "show", status: "acquiring", ids: { tvdb: 77041 } };
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData([...FOLLOWS_KEY, ""], followed ? [follow] : []);
    const episodes = [1, 2, 3].map((number) => ({ number, title: null, airDate: "2002-01-01" }));
    client.setQueryData(mediaSheetQuery("tvdb", "77041", "show").queryKey, { owned: true, status: "ended", episodes: { "2": episodes } } as never);
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, { ...COMPLETENESS, seasons: [COMPLETENESS.seasons[1]] });
    client.setQueryData(seasonsQuery("tvdb", "77041", "show").queryKey, {
      seasons: [], owned: { "2": [1, 2, 3] }, aired: { "2": 3 }, tally: null, heldAired: { "2": 3 }, missing: {},
    } as never);
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, rendererFor("saisons")!({
      type: "saisons", follow, seasons: [[2, 3, 0]],
    })));
    const cells = [...html.matchAll(/data-part="episode"[^>]*data-state="([^"]*)"/g)].map((match) => match[1]);
    expect(cells).toEqual(expected);
  });
});

// ANOTHER WORLD'S LIST, READ ONCE AS THE PAGE OPENED AND NEVER AGAIN, knows nothing of a show followed since.
describe("the panel of a show just followed, one season of it on its way", () => {
  it.each([
    ["its own list alone", undefined, ["pending", "pending", "acquiring", "acquiring"]],
    ["another world's list beside it, of before", [], ["pending", "pending", "acquiring", "acquiring"]],
  ])("keeps the states the server derived, and offers what found nothing: %s", async (_case, other, expected) => {
    await import("./panel-seasons");
    const client = new QueryClient();
    const follow = { title: TITLE, kind: "show", status: "acquiring", ids: { tvdb: 77041 }, onItsWay: 2, requesters: [] };
    client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
    client.setQueryData([...FOLLOWS_KEY, ""], [follow]);
    if (other !== undefined) client.setQueryData([...FOLLOWS_KEY, "loaded"], other);
    const episodes = (state: "pending" | "acquiring") => [1, 2].map((episode) => ({ episode, state }));
    client.setQueryData(completenessQuery("tvdb:77041").queryKey, { ...COMPLETENESS, seasons: [
      { season: 2, total: 2, owned: 0, queued: 0, announced: 0, episodes: episodes("pending") },
      { season: 1, total: 2, owned: 0, queued: 2, announced: 0, onItsWay: 2, episodes: episodes("acquiring") },
    ] });
    client.setQueryData(seasonsQuery("tvdb", "77041", "show").queryKey, {
      seasons: [], owned: {}, aired: { "1": 2, "2": 2 }, tally: null, heldAired: {}, missing: { "1": [1, 2], "2": [1, 2] },
      onItsWay: { "1": [1, 2] }, asked: [], searching: [], onlyAsked: {},
    } as never);
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, rendererFor("saisons")!({
      type: "saisons", follow, seasons: [[2, 2, 0], [1, 2, 0]],
    } as never)));
    const cells = [...html.matchAll(/data-part="episode"[^>]*data-state="([^"]*)"/g)].map((match) => match[1]);
    expect(cells).toEqual(expected);
    expect([...html.matchAll(/data-grab-season="[^"|]*\|(\d+)"/g)].map((match) => match[1])).toEqual(["2"]);
  });
});
