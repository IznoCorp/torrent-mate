// « En file » on a season is what the SERVER says of its card, on both surfaces ([551]).
//
// WHAT MAKES THIS NON-VACUOUS. The mark was a key of the browser's cache, written by the
// answer of the ask (`queued-seasons.ts`): a reload, or the same follow opened on another
// device, lost it while the ask was still waiting in the supervisor's queue. The card of
// the season now carries `searchQueued`, and both rows read it from the queue every screen
// reads. Nothing here presses the act: the queue alone says the season waits.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { queueKey } from "../../lib/queue";
import { rendererFor } from "../../ui/panel/contract";
import { askedSeasons } from "./asked-seasons";

vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
// THE REAL SERVER'S QUEUE, read under no scenario: the store's subscription has no server snapshot.
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));

const TITLE = "Silo";
const IDS = { tvdb: 403245 };

/**
 * A season asked and not yet searched: its card stands on « demandé ».
 *
 * @param season The season.
 * @param searchQueued Whether its ask waits in the supervisor's queue.
 * @returns The card, as `readAcquisitionQueue` serves it.
 */
function asked(season: number, searchQueued: boolean) {
  return {
    journeyId: null,
    acquisitionId: String(season),
    title: TITLE,
    kind: "show",
    ids: IDS,
    season,
    episode: null,
    trigger: "manual",
    absorbedBy: null,
    ladder: [
      { rung: "requested", state: "now", at: null },
      ...["searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"]
        .map((rung) => ({ rung, state: "pending", at: null })),
    ],
    ...(searchQueued ? { searchQueued: true } : {}),
  };
}

const QUEUE = { takeable: [], blocked: [], inFlight: [asked(2, true), asked(3, false)], arrivals: [], outages: [] };

/**
 * The marks of each season row drawn in a markup.
 *
 * @param html The markup.
 * @returns How many « En file » and « Demandée » marks it holds.
 */
function marks(html: string): { queued: number; requested: number } {
  const text = html.replace(/<[^>]*>/g, "|");
  return {
    queued: (html.match(/data-part="season\/queued"/g) ?? []).length,
    requested: text.split(`|${fr.screens.media.seasonRequested}|`).length - 1,
  };
}

describe("« En file » on a season", () => {
  it("is read from the season's served card", () => {
    const seasons = askedSeasons(QUEUE as never, { title: TITLE, kind: "show", ids: IDS });
    expect([seasons.get(2)?.queued, seasons.get(3)?.queued]).toEqual([true, false]);
  });

  it("is drawn on the media sheet's row with nothing kept by the browser, one mark at a time", async () => {
    void i18next.changeLanguage("fr");
    const { SeasonList } = await import("./season-list");
    const client = new QueryClient();
    client.setQueryData(queueKey(""), QUEUE);
    const html = renderToStaticMarkup(
      createElement(
        QueryClientProvider,
        { client },
        createElement(SeasonList, {
          followed: true,
          followTitle: TITLE,
          title: TITLE,
          sheet: { ids: IDS, seasons: [], episodes: {} },
          sheetInFlight: false,
          failed: false,
          ownershipKnown: true,
          seasons: [[2, 10, 0], [3, 10, 0]],
          owned: {},
          offCatalogue: {},
          owns: false,
          catalog: [{ number: 2, episodes: 10, airDate: "2024-11-15" }, { number: 3, episodes: 10, airDate: "2025-11-15" }],
        } as never),
      ),
    );
    expect(html.replaceAll("&#x27;", "'")).toContain(fr.screens.media.seasonWaitingOnPipeline);
    expect(marks(html)).toEqual({ queued: 1, requested: 1 });
  });

  it("is drawn on the follow panel's row too", async () => {
    void i18next.changeLanguage("fr");
    await import("./panel-seasons");
    const render = rendererFor("saisons");
    const client = new QueryClient();
    client.setQueryData(queueKey(""), QUEUE);
    const html = renderToStaticMarkup(
      createElement(
        QueryClientProvider,
        { client },
        render!({ type: "saisons", follow: { title: TITLE, kind: "show", ids: IDS }, seasons: [[2, 10, 0], [3, 10, 0]] }),
      ),
    );
    expect(marks(html)).toEqual({ queued: 1, requested: 1 });
  });
});
