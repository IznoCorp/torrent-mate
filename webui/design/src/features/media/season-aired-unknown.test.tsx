// A season whose aired count nobody knows is not a season that aired nothing.
//
// WHAT MAKES THIS NON-VACUOUS. A show never catalogued serves `aired: null` for its seasons. The row's body read
// `aired === 0 || aired === null` as one case and printed « Saison annoncée : aucun épisode diffusé pour l'instant. »
// over a season that may have aired whole: an unknown shown as nothing.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import fr from "../../i18n/fr.json";

vi.mock("./queued-seasons", () => ({ useQueuedSeasons: () => [] }));
vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => "",
}));

const TITLE = "Severance";

/** The text of the media sheet's row for a season nobody holds, of this aired count. */
async function sheetText(aired: number | null): Promise<string> {
  await i18next.changeLanguage("fr");
  const { SeasonList } = await import("./season-list");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(SeasonList, {
        followed: false,
        followTitle: TITLE,
        title: TITLE,
        sheet: { seasons: [{ number: 1, episodes: 9, airDate: null }], episodes: {} },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        seasons: aired === null ? [] : [[1, aired, 0]],
        owned: {},
        offCatalogue: {},
        owns: false,
        catalog: [{ number: 1, episodes: 9, airDate: null }],
      }),
    ),
  );
  return html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
}

describe("the media sheet's season whose aired count is unknown", () => {
  it("says the count is unknown, never that nothing aired", async () => {
    const text = await sheetText(null);
    expect(text).not.toContain(fr.screens.media.seasonAnnounced);
    expect(text).toContain(fr.screens.media.seasonAiredUnknown);
  });

  it("keeps « Saison annoncée » for a season that aired nothing", async () => {
    expect(await sheetText(0)).toContain(fr.screens.media.seasonAnnounced);
  });
});
