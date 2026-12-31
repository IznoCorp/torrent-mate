// A season just filed is never offered « Récupérer la saison N » (row 478: Catastrophe, dev).
//
// The sheet composes two reads: the queue (the journeys) and the seasons read (held, on its way, missing). The queue may
// drop the season's card before the seasons are read again: the answer still held says it on its way, never missing.
// The control draws the same count with nothing on its way, and the take IS offered.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { queueKey } from "../../lib/queue";

vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));

const TITLE = "Catastrophe (2015)"; // french-ok: a media title

/** The queue once season 2's tunnel has ended: nothing live carries it. */
const EMPTY_QUEUE = { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] };

/**
 * The list of a followed, owned show whose season 2 reads 0/6 and whose journey left the queue.
 *
 * @param onItsWay The numbers the seasons read still held says on their way.
 * @returns The markup.
 */
async function drawn(onItsWay: number[] = []): Promise<string> {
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
        coming: { 2: onItsWay.length },
        comingNumbers: { "2": onItsWay },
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

describe("SeasonList across a filing", () => {
  it("offers the take of a season missing for good (control)", async () => {
    const html = await drawn();
    expect(offered(html)).toEqual([`${TITLE}|2`]);
    expect(html).toContain('data-part="season/missing"');
    expect(html).toContain('data-part="season/missing-list"');
  });

  it("offers no take, and says no shortfall, while the season's journey just ended and its count is not read again", async () => {
    const html = await drawn([1, 2, 3, 4, 5, 6]);
    expect(offered(html)).toEqual([]);
    // NEITHER THE CHIP NOR THE LIST says « missing » about a season just filed.
    expect(html).not.toContain('data-part="season/missing"');
    expect(html).not.toContain('data-part="season/missing-list"');
  });
});
