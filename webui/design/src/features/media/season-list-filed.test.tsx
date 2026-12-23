// A season just filed is never offered « Récupérer la saison N » (row 478: Catastrophe, dev).
//
// WHAT MAKES THIS NON-VACUOUS. The sheet composes two reads: the queue (the tunnels) and the
// counts (the library's). A filed season's tunnel ends on the queue's read before the count
// has been read again, so for 8 to 15 s the row said « 0/6 · 6 manquants » and offered the
// take of a season already on disk. The control draws the very same stale count with no
// tunnel having just ended and asserts the take IS offered: a season missing for good keeps
// its act, and only the season whose tunnel just ended is withheld.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { queueKey } from "../../lib/queue";
import { completenessQuery } from "../../lib/season-rows";
import { holdFiledSeason, releaseSeason, settlingSeasons } from "./season-settling";

vi.mock("./queued-seasons", () => ({ useQueuedSeasons: () => [] }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));

const TITLE = "Catastrophe (2015)"; // french-ok: a media title

/** The queue once season 2's tunnel has ended: nothing live carries it. */
const EMPTY_QUEUE = { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] };

/**
 * The list of a followed, owned show whose season 2 reads 0/6 — the count not yet read again.
 *
 * @returns The markup.
 */
async function drawn(): Promise<string> {
  const { SeasonList } = await import("./season-list");
  const client = new QueryClient();
  client.setQueryData(queueKey(""), EMPTY_QUEUE);
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client },
      createElement(SeasonList, {
        followed: true,
        followTitle: TITLE,
        title: TITLE,
        sheet: { ids: { tvdb: 289771 }, seasons: [], episodes: {} },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        seasons: [[2, 6, 0]],
        owned: { "2": [] },
        // What the seasons read serves as missing of the season: its six aired episodes (row 801).
        missing: { "2": [1, 2, 3, 4, 5, 6] },
        offCatalogue: {},
        owns: true,
        catalog: [{ number: 2, episodes: 6, airDate: "2016-01-04" }],
      }),
    ),
  );
}

/**
 * The seasons of the markup the take is offered for.
 *
 * @param html The markup.
 * @returns The `data-grab-season` values.
 */
function offered(html: string): string[] {
  return [...html.matchAll(/data-grab-season="([^"]*)"/g)].map((match) => match[1]);
}

afterEach(() => {
  for (const season of settlingSeasons(TITLE)) releaseSeason(TITLE, season);
});

describe("SeasonList across a filing", () => {
  it("offers the take of a season missing for good (control)", async () => {
    const html = await drawn();
    expect(offered(html)).toEqual([`${TITLE}|2`]);
    expect(html).toContain('data-part="season/missing"');
    expect(html).toContain('data-part="season/missing-list"');
  });

  it("offers no take, and says no shortfall, while the season's tunnel just ended and its count is stale", async () => {
    const client = new QueryClient();
    vi.spyOn(client, "invalidateQueries").mockReturnValue(new Promise(() => {}));
    void holdFiledSeason(client, TITLE, { id: "1", type: "TunnelDone", data: { season: 2, episode: null } });
    const html = await drawn();
    expect(offered(html)).toEqual([]);
    // NEITHER THE CHIP NOR THE LIST says « missing » about a season just filed.
    expect(html).not.toContain('data-part="season/missing"');
    expect(html).not.toContain('data-part="season/missing-list"');
  });
});

describe("holdFiledSeason", () => {
  const done = (data: Record<string, unknown>, replay?: true) => ({ id: "1", type: "TunnelDone", data, ...(replay ? { replay } : {}) });

  it("holds the season, asks the count reads again, and lets go once they answered", async () => {
    const client = new QueryClient();
    const answers: (() => void)[] = [];
    const asked = vi.spyOn(client, "invalidateQueries").mockImplementation(
      () => new Promise<void>((resolve) => { answers.push(resolve); }),
    );
    const settled = holdFiledSeason(client, TITLE, done({ season: 2, episode: null }));
    expect([...settlingSeasons(TITLE)]).toEqual([2]);
    expect(asked.mock.calls.map(([filters]) => filters?.queryKey)).toEqual([
      ["/api/v1/media"],
      completenessQuery(TITLE).queryKey,
    ]);
    // ONE READ ANSWERED IS NOT BOTH: the hold waits for the pair.
    answers[0]();
    await Promise.resolve();
    expect([...settlingSeasons(TITLE)]).toEqual([2]);
    answers[1]();
    await settled;
    expect([...settlingSeasons(TITLE)]).toEqual([]);
  });

  it("lets go when a re-read fails: a count that cannot be read must not hide the act for good", async () => {
    const client = new QueryClient();
    vi.spyOn(client, "invalidateQueries").mockRejectedValue(new Error("down"));
    await holdFiledSeason(client, TITLE, done({ season: 3, episode: null }));
    expect([...settlingSeasons(TITLE)]).toEqual([]);
  });

  it.each([
    ["an episode's tunnel", { season: 2, episode: 4 }, undefined],
    ["a tunnel naming no season", { season: null, episode: null }, undefined],
    ["a replayed end", { season: 2, episode: null }, true as const],
  ])("holds nothing for %s", async (_name, data, replay) => {
    const client = new QueryClient();
    const asked = vi.spyOn(client, "invalidateQueries");
    await holdFiledSeason(client, TITLE, done(data, replay));
    expect(asked).not.toHaveBeenCalled();
    expect([...settlingSeasons(TITLE)]).toEqual([]);
  });

  it("holds nothing for another event", async () => {
    const client = new QueryClient();
    await holdFiledSeason(client, TITLE, { id: "1", type: "TunnelClosed", data: { season: 2, episode: null } });
    expect([...settlingSeasons(TITLE)]).toEqual([]);
  });
});
