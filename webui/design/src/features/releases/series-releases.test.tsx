// « Chercher une autre release » on a series lists the candidates of each item still being acquired (row 836, L11).
//
// WHAT MAKES THIS NON-VACUOUS. Asked with the follow's key alone, the server reads a series as a film and answers
// no candidate. The read is run as the page runs it: it must ask with the season (and the episode) of every live
// card of the medium and join the answers, each release once; the page must head each season's candidates.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Release } from "./types";
import { openItemsOf } from "./open-items";

const asked: string[] = [];
const captured = vi.hoisted(() => ({ options: null as null | { queryFn: () => Promise<unknown>; enabled?: boolean; queryKey: unknown[] } }));
vi.mock("./no-tracker", () => ({ useNoTrackerOn: () => false }));
vi.mock("@tanstack/react-query", () => ({
  useQuery: (options: never) => void (captured.options = options),
}));
// The screen reads the follows for an empty list's cause (row 857): none here, and its query must not take the capture.
vi.mock("../../lib/own-quality", () => ({ useFollowOf: () => undefined, useFollowsRead: () => true, useRequestOf: () => ({ data: undefined }) }));
vi.mock("../../lib/query-client", () => ({ sharedQueryClient: undefined,
  read: async (_path: string, query: URLSearchParams) => {
    asked.push(query.toString());
    const season = Number(query.get("season"));
    // A whole-series pack answers every ask; each season answers its own release.
    return [release("pack", null), release(`s${season}`, season)];
  },
}));

/** A release of one season, or a pack. */
function release(id: string, season: number | null): Release {
  return { id, name: `An.Invented.Show.${id}`, resolution: "1080p", source: "WEB", language: "fr", seeders: 3, sizeGigabytes: 1, score: 9, tracker: "c411", freeleech: null, ratioCost: { sizeBytes: 1024 ** 3, downloadFactor: null, costBytes: null }, season, episode: null, yearUnsaid: false, firstForCost: null };
}

/** A live card of a show, in flight; « Other » is another medium. */
function card(title: string, season: number | null, episode: number | null) {
  return { title, ids: { tvdb: title === "Other" ? 2 : 1 }, kind: "show", season, episode, acquisitionId: `a-${title}-${season}-${episode}` };
}

const queries = await import("./queries");
const { useReleases } = queries;

describe("the items a series' picker asks for", () => {
  it("are its live cards' seasons and episodes, each once, a season before its episodes", () => {
    const queue = { inFlight: [card("Show", 2, 3), card("Show", 1, null), card("Show", 1, null), card("Other", 4, null)], arrivals: [], blocked: [] };
    expect(openItemsOf(queue as never, "tvdb:1")).toEqual([{ season: 1, episode: null }, { season: 2, episode: 3 }]);
  });

  it("are none for a film, and not known while the queue has not landed", () => {
    expect(openItemsOf({ inFlight: [card("Film", null, null)], arrivals: [], blocked: [] } as never, "tvdb:1")).toEqual([]);
    expect(openItemsOf(undefined, "tvdb:1")).toBeNull();
  });
});

describe("the releases read of a series", () => {
  beforeEach(() => void (asked.length = 0));

  it("asks each item with its season and episode and joins the answers, each release once", async () => {
    useReleases([{ season: 1, episode: null }, { season: 2, episode: 3 }], "tvdb:1");
    const listed = (await captured.options!.queryFn()) as Release[];
    expect(asked).toEqual(["followedId=tvdb%3A1&season=1", "followedId=tvdb%3A1&season=2&episode=3"]);
    expect(listed.map((one) => one.id)).toEqual(["pack", "s1", "s2"]);
  });

  it("asks a film by its key alone, and nothing while the items are not known", async () => {
    useReleases([], "tvdb:1");
    await captured.options!.queryFn();
    expect(asked).toEqual(["followedId=tvdb%3A1"]);
    useReleases(null, "tvdb:1");
    expect(captured.options!.enabled).toBe(false);
  });
});

describe("the take's list of a series", () => {
  it("is the list the page asked by its items, not the key alone's", () => {
    useReleases([{ season: 1, episode: null }], "tvdb:1");
    const keys: unknown[] = [];
    queries.installReleasesLookup({ getQueryData: (key: unknown[]) => void keys.push(key) } as never);
    queries.releases?.("tvdb:1");
    expect(keys).toEqual([["/api/v1/acquisition/releases", "tvdb:1", "1:"]]);
  });
});

describe("the release page of a series", () => {
  it("heads each season's candidates with its season", async () => {
    vi.resetModules();
    vi.doMock("@tanstack/react-router", () => ({ useParams: () => ({ title: "Show" }), useSearch: () => ({ key: "tvdb:1" }) }));
    vi.doMock("./queries", () => ({ useReleases: () => ({ data: [release("p", null), release("a", 1), release("b", 2), release("c", 2)] }) }));
    vi.doMock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
    vi.doMock("../../ui/icon", () => ({ Icon: () => null }));
    vi.doMock("../../lib/queue", () => ({ useAcquisitionQueue: () => ({ data: { inFlight: [card("Show", 1, null), card("Show", 2, null)], arrivals: [], blocked: [] } }) }));
    vi.doMock("../../lib/store-access", () => ({ useStoreContent: () => "" }));
    vi.doMock("../../lib/mock-sample", () => ({ readsTheMocksSample: () => false }));
    await i18next.changeLanguage("fr");
    const { ReleasesScreen } = await import("./releases-screen");
    const html = renderToStaticMarkup(createElement(ReleasesScreen));
    const headings = [...html.matchAll(/data-part="release\/season">([^<]*)</g)].map((match) => match[1]);
    expect(headings).toEqual([1, 2].map((season) => i18next.t("screens.releases.seasonHeading", { season })));
  });
});
