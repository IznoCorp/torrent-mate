// The sheet of a show the library does not hold says its catalogue once, and never « ? ép. » (row 786).
//
// WHAT MAKES THIS NON-VACUOUS. The sheet is the one the server serves for a followed show with no aired data: the
// specials and two seasons, no air date, and a seasons read that lists nothing. The screen printed « Catalogue connu
// 3 saisons · 17 épisodes » — the specials counted as a season — over rows « Saison 0 · ? ép. », « Saison 1 · ? ép. »
// while the same sheet's head knew each season's count. The whole screen is rendered, its two blocks unmocked.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import FR from "../../i18n/fr.json";

const held = vi.hoisted(() => ({ sheet: undefined as unknown, seasons: undefined as unknown }));

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tvdb", id: "424242" }) }));
vi.mock("../../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/store-access")>()),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  useServerStateVersion: () => 0,
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));
// THE SURFACES AROUND THE LIBRARY BLOCK are not under test and each reads its own stores.
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queued-seasons", () => ({ useQueuedSeasons: () => [] }));
vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed(held.sheet),
  useMediaSeasons: () => landed(held.seasons),
  useMediaFiles: () => landed(undefined),
  useFollowCompleteness: () => landed(undefined),
}));

// An invented show nobody holds: the specials, and two seasons of eight episodes with no air date.
const SHOW = { kind: "show", title: "Les Veilleurs du phare", year: 2031, owned: false, ids: { tvdb: 424242 }, episodes: {} };
const SEASONS = [{ number: 0, episodes: 1, airDate: null }, { number: 1, episodes: 8, airDate: null },
  { number: 2, episodes: 8, airDate: null }];
const NOTHING_AIRED = { seasons: [], owned: {}, aired: {} };

// The short word for « episodes », read from the resources, and the « ? » the rows used to print before it.
const SHORT = FR.screens.media.episodesShort;
const UNKNOWN = `? ${SHORT}`;
const LISTED = "8 ép. · diffusion inconnue"; // french-ok: the rendered row
const UNCOUNTED = "nombre d'épisodes inconnu"; // french-ok: the rendered row

/** The screen's markup over the held sheet and seasons read. */
async function screen(): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(MediaScreen, { readFollows: () => [], crossSeed: () => null }),
    ),
  );
}

/** A markup's text, its tags dropped. */
const textOf = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

/** The value of the « Catalogue connu » line. */
function catalogueLine(html: string): string {
  const line = /data-line="catalogue"[^>]*>(.*?)<\/div>/.exec(html)?.[1] ?? "";
  return textOf(line).trim();
}

beforeEach(async () => {
  held.sheet = { ...SHOW, seasons: SEASONS };
  held.seasons = NOTHING_AIRED;
  await i18next.changeLanguage("fr");
});

describe("the sheet of a show the library does not hold", () => {
  it("counts its catalogue without the specials", async () => {
    expect(catalogueLine(await screen())).toBe("Catalogue connu 2 saisons · 16 épisodes"); // french-ok: the rendered line
  });

  it("draws a row for each season, none for the specials", async () => {
    const html = await screen();
    expect(html.match(/data-part="season"/g)).toHaveLength(2);
    expect(textOf(html)).not.toContain(`${i18next.t("common.season")} 0`);
  });

  it("says each season's listed count with no aired count, never « ? ép. »", async () => {
    const text = textOf(await screen());
    expect(text.split(LISTED)).toHaveLength(3);
    expect(text).not.toContain(UNKNOWN);
  });

  it("says the count is unknown where the catalogue gives none, and prints no episode total", async () => {
    held.sheet = { ...SHOW, seasons: [SEASONS[1], { number: 2, episodes: null, airDate: null }] };
    const html = await screen();
    expect(textOf(html)).toContain(UNCOUNTED);
    expect(textOf(html)).not.toContain(UNKNOWN);
    expect(catalogueLine(html)).toBe("Catalogue connu 2 saisons"); // french-ok: the rendered line
  });

  it("keeps the aired count where the seasons read gives one", async () => {
    held.seasons = { seasons: SEASONS, owned: {}, aired: { "1": 6, "2": null } };
    const text = textOf(await screen());
    expect(text).toContain(`6 ${SHORT}`);
    expect(text.split(LISTED)).toHaveLength(2);
  });
});
