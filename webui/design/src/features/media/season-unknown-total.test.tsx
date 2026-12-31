// A season whose total is unknown prints what the library holds, in words — never « 5/? » (row 628, row 625 item 3).
//
// WHAT MAKES THIS NON-VACUOUS. Chernobyl S01 is held with five episodes and no catalogue: the seasons read serves
// `episodes: null`, so the total is unknown. Both season lists printed `${owned}/${total ?? "?"}` — « 5/? » — a
// fraction asserting a denominator nobody has. The same season with a KNOWN total keeps its fraction.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import { queueKey } from "../../lib/queue";
import { rendererFor } from "../../ui/panel/contract";

vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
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
// WHAT THE SEASONS READ ANSWERS: the rows are counted from it, so each case serves its own.
const served = vi.hoisted(() => ({ seasons: {} as unknown }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSeasons: () => ({ data: served.seasons }),
  useMediaSheet: () => ({ data: { owned: true, episodes: {} } }),
}));

const TITLE = "Chernobyl";

/** The text of the follow panel's season rows for these seasons, `[number, aired, held]`. */
async function panelText(seasons: [number, number | null, number][]): Promise<string> {
  await import("./panel-seasons");
  served.seasons = {
    seasons: seasons.map(([number]) => ({ number, offCatalogue: [] })),
    owned: Object.fromEntries(seasons.map(([number, , held]) => [number, Array.from({ length: held }, (_, at) => at + 1)])),
    aired: Object.fromEntries(seasons.map(([number, aired]) => [number, aired])),
    heldAired: Object.fromEntries(seasons.map(([number, aired, held]) => [number, aired === null ? null : held])),
  };
  const render = rendererFor("saisons");
  const client = new QueryClient();
  client.setQueryData(queueKey(""), { takeable: [], blocked: [], inFlight: [], arrivals: [], outages: [] });
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client },
      render!({ type: "saisons", follow: { title: TITLE, kind: "show", status: "up_to_date", ids: { tmdb: 87108 } }, seasons }),
    ),
  );
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

/** The text of the media sheet's season rows for a held season of this aired count. */
async function sheetText(aired: number | null): Promise<string> {
  const { SeasonList } = await import("./season-list");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(SeasonList, {
        followed: false,
        followTitle: TITLE,
        title: TITLE,
        sheet: { seasons: [{ number: 1, episodes: aired, airDate: null }], episodes: {} },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        seasons: [[1, aired, 5]],
        owned: { "1": [1, 2, 3, 4, 5] },
        offCatalogue: {},
        owns: true,
        catalog: [{ number: 1, episodes: aired, airDate: null }],
      }),
    ),
  );
  return html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

const HELD_WORDS = () => i18next.t("common.heldEpisodes", { count: 5 });

describe("the follow panel's season with an unknown total", () => {
  it("says what the library holds in words, never « 5/? »", async () => {
    await i18next.changeLanguage("fr");
    const text = await panelText([[1, null, 5]]);
    expect(text).toContain(HELD_WORDS());
    expect(text).not.toContain("5/?");
  });

  it("keeps the fraction where the total is known", async () => {
    await i18next.changeLanguage("fr");
    expect(await panelText([[1, 8, 5]])).toContain("5/8");
  });
});

describe("the follow panel's season with no episode to draw", () => {
  it.each([[0, "screens.media.seasonAnnounced"], [null, "screens.media.seasonAiredUnknown"]] as const)(
    "never opens on nothing (aired: %s)", async (aired, words) => {
      await i18next.changeLanguage("fr");
      expect((await panelText([[1, aired, 0]])).replaceAll("&#x27;", "'")).toContain(i18next.t(words).replace(/\s+/g, " "));
    });
});

describe("the media sheet's season with an unknown total", () => {
  it("says what the library holds in words, never « 5/? »", async () => {
    await i18next.changeLanguage("fr");
    const text = await sheetText(null);
    expect(text).toContain(HELD_WORDS());
    expect(text).not.toContain("5/?");
  });

  it("keeps the fraction where the total is known", async () => {
    await i18next.changeLanguage("fr");
    expect(await sheetText(8)).toContain("5/8");
  });
});
