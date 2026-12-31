// No « Récupérer la saison N » on the follow panel for a season a tunnel is carrying (row 420).
//
// WHAT MAKES THIS NON-VACUOUS. The Rookie's season 3 pack waits on its show's medium lock
// before sort: its card is titled with the release's name, and only the identity and season
// its grab gives it say it is The Rookie's season 3. The panel's rows read live recoveries by
// the medium's TITLE alone, so the season on its way still offered the take — a press would
// grab again a season already downloaded. The sheet's rows match by identity since row 417;
// the panel's now do too.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import { queueKey } from "../../lib/queue";
import { seasonsQuery } from "../../lib/season-rows";
import { rendererFor } from "../../ui/panel/contract";

vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ askForSeason: vi.fn() }));
// THE ACCOUNT MAY TAKE A SEASON: only what the season carries can withhold the act.
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
// THE REAL SERVER'S QUEUE, read under no scenario: the store's subscription has no server snapshot.
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));
// The cache's version has no server snapshot either; the panel reads it only to redraw.
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));

const TITLE = "The Rookie : Le Flic de Los Angeles"; // french-ok: a media title

// Season 3's tunnel: arrived, waiting on the show's lock, not yet identified.
const TUNNEL = {
  journeyId: "8c7275ce004d43b7bc672f630cb2b554",
  title: "The.Rookie.2018.S03.MULTI.VFF.WEBRIP.1080p.x265-KFL",
  kind: "show",
  ids: { tvdb: 350665 },
  season: 3,
  episode: null,
  trigger: null,
  absorbedBy: null,
  ladder: [
    ...["requested", "searched", "grabbed", "downloading"].map((rung) => ({ rung, state: "skipped", at: null })),
    { rung: "arrived", state: "now", at: null },
    ...["identified", "shelved", "verified"].map((rung) => ({ rung, state: "pending", at: null })),
  ],
};

/**
 * The follow panel's two seasons, while season 3's tunnel runs.
 *
 * @param status Where the follow stands.
 * @param searching The seasons a search pass looks for.
 * @returns The markup.
 */
async function panel(status?: "verifying", searching: number[] = []): Promise<string> {
  await import("./panel-seasons");
  const render = rendererFor("saisons");
  expect(render).not.toBeNull();
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [TUNNEL], outages: [] });
  client.setQueryData(seasonsQuery("tvdb", "350665", "show").queryKey,
    { seasons: [], owned: {}, aired: {}, heldAired: {}, tally: null, offCatalogue: {}, missing: {}, onItsWay: {}, asked: [], searching });
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client },
      render!({ type: "saisons", follow: { title: TITLE, kind: "show", ids: { tvdb: 350665 }, status }, seasons: [[2, 20, 0], [3, 20, 0]] }),
    ),
  );
}

describe("The follow panel's seasons of a show whose season a tunnel carries", () => {
  it("offers no take for that season, and still offers the season nothing carries", async () => {
    const html = await panel();
    expect([...html.matchAll(/data-grab-season="([^"]*)"/g)].map((match) => match[1])).toEqual([`${TITLE}|2`]);
  });

  // NO BLANK FOR HOURS: what brings the season says why it offers no act.
  it("keeps no place under the season a tunnel carries", async () => {
    expect(await panel()).not.toContain('data-part="season/grab-place"');
  });

  // THE VERIFICATION ENDS BY ITSELF, and the act coming back moved every row below it (« les écrans sautent »). // french-ok: operator's words
  it("keeps the act's place, unseen, while the show is being verified, under the season that had the act", async () => {
    const html = await panel("verifying");
    expect(html).not.toContain("data-grab-season");
    expect(html.match(/<span[^>]*data-part="season\/grab-place"[^>]*>/g)).toEqual([expect.stringMatching(/invisible[^>]*aria-hidden="true"|aria-hidden="true"[^>]*invisible/)]);
  });

  // A SEARCH PASS HIDES THE ACT AND ITS END IN VAIN BRINGS IT BACK: both seasons are searched, season 3 is on its way too.
  it("keeps the act's place, unseen, while a search alone withholds it, and none under the season on its way", async () => {
    const html = await panel(undefined, [2, 3]);
    expect(html).not.toContain("data-grab-season");
    expect(html.match(/data-part="season\/grab-place"/g)).toHaveLength(1);
  });
});
