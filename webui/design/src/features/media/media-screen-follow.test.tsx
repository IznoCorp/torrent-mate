// The sheet's « Suivi » reads the follow the stores hold (row 409: The Rookie, D10 and D12).
//
// WHAT MAKES THIS NON-VACUOUS. The filed show's sheet is titled after its folder, the
// colon stripped (« The Rookie Le Flic de Los Angeles »), and its follow after the
// provider (« The Rookie : Le Flic de Los Angeles »), both at tvdb 350665. Read by title,
// the screen found no follow and the « Informations » row said « inactif » for an
// active follow, and « actif » for a paused one once found.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";

const SHEET = {
  kind: "show", title: "The Rookie Le Flic de Los Angeles", year: 2018, owned: true, // french-ok: a media title
  ids: { tvdb: 350665, tmdb: 79744 }, seasons: [], episodes: {},
};

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tvdb", id: "350665" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "member", forbidden: [], holds: () => true, holdsAny: () => true }),
}));
// THE SURFACES AROUND THE « INFORMATIONS » ROW are not under test and each reads its own stores.
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed(SHEET),
  useMediaSeasons: () => landed({ seasons: [], owned: {}, aired: {} }),
  useFollowCompleteness: () => landed(undefined),
}));

/**
 * The text of the « Suivi » row of the sheet rendered over these follows.
 *
 * @param follows The follows the stores hold.
 * @returns The row's text.
 */
async function followRow(follows: unknown[]): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  void i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(MediaScreen, { readFollows: () => follows, followPauses: () => [], crossSeed: () => null }),
    ),
  );
  const text = html.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
  const at = text.indexOf(`|${fr.screens.media.follow}|`);
  return text.slice(at, at + 40);
}

const FOLLOW = { title: "The Rookie : Le Flic de Los Angeles", ids: { tvdb: 350665 }, kind: "show" }; // french-ok: a media title

describe("MediaScreen's « Suivi » row", () => {
  it("reads the follow found by identity as active, whatever its title", async () => {
    expect(await followRow([{ ...FOLLOW, status: "up_to_date" }])).toContain(`|${fr.states.active}|`);
  });

  it("reads a paused follow as paused, as Suivis does", async () => {
    expect(await followRow([{ ...FOLLOW, status: "disabled" }])).toContain(`|${fr.states.paused}|`);
  });
});
