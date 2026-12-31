// No « Récupérer la saison N » for a season a tunnel is carrying (row 414: The Rookie, D20, D2).
//
// WHAT MAKES THIS NON-VACUOUS. The Rookie's season packs were added in qBittorrent, so
// each tunnel carries no acquisition: its card is titled with the release's name, and
// only its served identity (`ids`) and `season` say it is The Rookie's season 3. The row
// read live recoveries by the medium's TITLE alone, so the season dispatching in its
// tunnel still offered the take — a press would grab again a season already downloaded —
// and said nothing of the tunnel. The row now withholds the take and says where the
// tunnel stands, in the ladder's words.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { queueKey } from "../../lib/queue";

vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
// THE ACCOUNT MAY TAKE A SEASON: only what the season carries can withhold the act.
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
// THE REAL SERVER'S QUEUE, read under no scenario: the store's subscription has no server snapshot.
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));

const TITLE = "The Rookie : Le Flic de Los Angeles"; // french-ok: a media title

/**
 * The ladder of a tunnel with no acquisition, dispatching: nothing asked, searched or
 * grabbed, arrived and identified, « rangé » in motion.
 *
 * @returns The ladder.
 */
function dispatchingLadder() {
  return [
    ...["requested", "searched", "grabbed", "downloading"].map((rung) => ({ rung, state: "skipped", at: null })),
    ...["arrived", "identified"].map((rung) => ({ rung, state: "done", at: null })),
    { rung: "shelved", state: "now", at: null },
    { rung: "verified", state: "pending", at: null },
  ];
}

// Season 3's tunnel: a torrent added by hand, identified as The Rookie, dispatching.
const TUNNEL = {
  journeyId: "8c7275ce004d43b7bc672f630cb2b554",
  title: "The.Rookie.2018.S03.MULTI.VFF.WEBRIP.1080p.x265-KFL",
  kind: "show",
  ids: { tvdb: 350665 },
  season: 3,
  episode: null,
  trigger: null,
  absorbedBy: null,
  ladder: dispatchingLadder(),
};

/**
 * The list a followed show the library holds nothing of draws, while season 3's tunnel runs.
 *
 * @returns The markup.
 */
async function drawn(): Promise<string> {
  const { SeasonList } = await import("./season-list");
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [TUNNEL], outages: [] });
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client },
      createElement(SeasonList, {
        followed: true,
        followTitle: TITLE,
        title: TITLE,
        sheet: { ids: { tvdb: 350665 }, seasons: [], episodes: {} },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        seasons: [[2, 20, 0], [3, 20, 0]],
        owned: {},
        offCatalogue: {},
        owns: false,
        catalog: [{ number: 2, episodes: 20, airDate: "2019-09-29" }, { number: 3, episodes: 14, airDate: "2021-01-03" }],
      }),
    ),
  );
}

describe("SeasonList on a followed show whose season a tunnel carries", () => {
  it("offers no take for that season, and still offers the season nothing carries", async () => {
    const html = await drawn();
    expect([...html.matchAll(/data-grab-season="([^"]*)"/g)].map((match) => match[1])).toEqual([`${TITLE}|2`]);
  });

  // THE ACT'S PLACE STAYS: withdrawn and drawn again as a search came and went, it moved every row below it (preprod,
  // 2026-12-31: « les écrans sautent »). Hidden from sight and from a reader, it is no act. // french-ok: operator's words
  it("keeps the act's place, unseen, under the season that offers none", async () => {
    const html = await drawn();
    expect(html.match(/<span[^>]*data-part="season\/grab-place"[^>]*>/g)).toEqual([expect.stringMatching(/invisible[^>]*aria-hidden="true"|aria-hidden="true"[^>]*invisible/)]);
  });

  it("says the season is on its way, at the rung its tunnel stands on", async () => {
    void i18next.changeLanguage("fr");
    const text = (await drawn()).replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
    expect(text).toContain(`|${fr.screens.media.seasonOnItsWay}|`);
    expect(text).toContain(`|${fr.surfaces.ladder.rungsInProgress.shelved}|`);
    expect(text).not.toContain(`|${fr.screens.media.seasonRequested}|`);
  });
});
