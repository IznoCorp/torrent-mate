// A followed film's panel never asks for its seasons (F4 of the dev pass, row 574).
//
// WHAT MAKES THIS NON-VACUOUS. A film has no seasons: the server answers its seasons address
// 404 `media.not_found`, and the panel asked it on every render. The read's own query is built
// even when it is disabled, so the assertion is on the call the panel makes: the seasons read
// is not wanted for a film, and is wanted for a show at the same panel.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "../../i18n";
import { queueKey } from "../../lib/queue";
import { rendererFor } from "../../ui/panel/contract";

const seasonsAsked: unknown[][] = [];

/** A read that is out, as the query hooks report it. */
const out = () =>
  ({ isError: false, isPending: true, isFetching: true, isPlaceholderData: false, data: undefined, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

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
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSeasons: (...asked: unknown[]) => {
    seasonsAsked.push(asked);
    return out();
  },
  useMediaSheet: () => out(),
}));

const TITLE = "Le Voyage dans la Lune"; // french-ok: a media title

/** Renders the seasons block of a followed medium, and returns the arguments its seasons read was asked with. */
function seasonsReadArgs(follow: { title: string; ids: Record<string, number>; kind?: string }): unknown[] {
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
  const render = rendererFor("saisons");
  expect(render).not.toBeNull();
  renderToStaticMarkup(createElement(QueryClientProvider, { client }, render!({ type: "saisons", follow, seasons: [] })));
  expect(seasonsAsked.length).toBeGreaterThan(0);
  return seasonsAsked[seasonsAsked.length - 1];
}

describe("The follow panel's seasons read", () => {
  beforeEach(() => {
    seasonsAsked.length = 0;
  });

  it("is not wanted for a followed film: a film has no seasons, and its address answers 404", async () => {
    await import("./panel-seasons");
    const asked = seasonsReadArgs({ title: TITLE, ids: { tmdb: 93856 }, kind: "movie" });
    expect(asked[3]).toBe(false);
  });

  it("is wanted for a followed show at the same panel", async () => {
    await import("./panel-seasons");
    const asked = seasonsReadArgs({ title: "The Rookie", ids: { tvdb: 350665 }, kind: "show" });
    expect(asked[3]).not.toBe(false);
  });
});
