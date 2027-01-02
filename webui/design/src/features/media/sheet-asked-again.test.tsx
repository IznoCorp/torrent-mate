// A sheet whose reads were refused, asked again: what stands on the page stays there until the answer.
//
// WHAT MAKES THIS NON-VACUOUS. The query library says « pending » of a refused read asked again, as of one never made, so
// everything under the cast was taken away for lines, and a phone standing at the foot of the sheet went back to its top
// each time the application was come back to (read as each account, 2027-01-02).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import { sheetPart } from "./variants";

const landed = { isError: false, isPending: false, isFetching: false, isPlaceholderData: false, errorUpdateCount: 0, error: null, refetch: vi.fn() };
const SHEET = { ...landed, data: { title: "An Invented Show", kind: "show", owned: true } };
/** A read never answered: the first one, or one asked again after a refusal. */
const asked = (refusals: number) => ({ ...landed, data: undefined, isPending: true, isFetching: true, errorUpdateCount: refusals });
const reads = vi.hoisted(() => ({ sheet: null as unknown, seasons: null as unknown }));

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tvdb", id: "403245" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./media-details", () => ({ MediaDetails: () => null }));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => reads.sheet,
  useMediaSeasons: () => reads.seasons,
  useSheetEpisodesAfterwards: () => undefined,
  useFollowCompleteness: () => ({ ...landed, data: undefined }),
}));

/** The sheet, drawn over the two reads. */
async function drawn(): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() },
    createElement(MediaScreen, { readFollows: () => [], followPauses: () => [], crossSeed: () => null })));
}

/** Whether what stands under the cast is taken away. */
const waits = (html: string) => html.includes(`class="${sheetPart({ waits: true })}" data-part="media/held"`);

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  reads.sheet = SHEET;
});

describe("a sheet whose seasons were refused, asked again", () => {
  it("keeps its page and its surface, which says the read is out", async () => {
    reads.seasons = asked(1);
    const html = await drawn();
    expect(waits(html)).toBe(false);
    expect(html).toContain('data-part="surface-error/again"');
  });

  it("still waits for seasons never answered", async () => {
    reads.seasons = asked(0);
    const html = await drawn();
    expect(waits(html)).toBe(true);
    expect(html).not.toContain('data-part="surface-error"');
  });
});

describe("a sheet itself refused, asked again", () => {
  it.each([
    ["with nothing carried", {}],
    ["over what the tap knew", { data: { title: "An Invented Show", kind: "show" }, isPending: false, isPlaceholderData: true }],
  ])("keeps its surface (%s)", async (_case, held) => {
    reads.sheet = { ...asked(1), ...held };
    reads.seasons = { ...landed, data: { seasons: [] } };
    const html = await drawn();
    expect(waits(html)).toBe(false);
    expect(html).toContain('data-part="surface-error/again"');
    expect(html).toContain(fr.surfaces.error.retry);
  });
});
