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
import { completenessQuery, type FollowCompleteness } from "../../lib/season-rows";
import { queueKey } from "../../lib/queue";
import { rendererFor } from "../../ui/panel/contract";

vi.mock("./queued-seasons", () => ({ useQueuedSeasons: () => [] }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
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
  source: "cache",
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
    client.setQueryData(completenessQuery(TITLE).queryKey, COMPLETENESS);
    const html = renderToStaticMarkup(
      createElement(
        QueryClientProvider,
        { client },
        render!({
          type: "saisons",
          follow: { title: TITLE, status: "pending", ids: { tvdb: 77041 } },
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
    client.setQueryData(completenessQuery(TITLE).queryKey, { ...COMPLETENESS, seasons: [COMPLETENESS.seasons[1]] });
    const html = renderToStaticMarkup(
      createElement(
        QueryClientProvider,
        { client },
        render!({
          type: "saisons",
          follow: { title: TITLE, status: "pending", ids: { tvdb: 77041 } },
          seasons: [[2, 3, 0]],
        }),
      ),
    );
    expect(html).not.toContain(i18next.t("screens.media.episodeState.pending"));
    expect(html).toContain(i18next.t("screens.media.episodeState.unverified"));
  });
});
