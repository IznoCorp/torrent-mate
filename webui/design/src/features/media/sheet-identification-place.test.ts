// The sheet keeps the place of « Identification » while it is read, and offers its buttons only once they stand still.
//
// WHAT MAKES THIS NON-VACUOUS. The real screen and the real block, over a cache that holds the decisions or does not
// yet: the block came after the buttons and pushed them down under the finger (dev, 2026-12-29).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";
import { skeleton } from "../../ui/variants";

const TITLE = "The Quiet Tin Orchard";
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tmdb", id: "424242" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("../../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: new Proxy({}, { get: () => "" }) }) }));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ known: true, id: "alice", holds: () => true, holdsAny: () => true }),
}));
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("./media-library-facts", () => ({ MediaLibraryFacts: () => null }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed({ kind: "movie", title: TITLE, year: 2031, owned: true, ids: { tmdb: 424242 } }),
}));

/** The sheet as it is drawn, the decisions read or still out. */
async function sheet(decisions: unknown): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  const client = new QueryClient();
  if (decisions !== undefined) client.setQueryData(["/api/v1/decisions/"], decisions);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(MediaScreen, { readFollows: () => [], crossSeed: () => null, followPauses: () => [], kind: "movie" })));
}

/** How many rows a part of the sheet is drawn in. */
const rows = (html: string, part: string) =>
  (new RegExp(`<section data-part="${part}".*?</section>`).exec(html)?.[0].match(/data-part="key-value"/g) ?? []).length;

const DECISION = {
  id: 7, folder: TITLE, title: TITLE, kind: "movie", mediaId: null, state: "resolved", settledBy: "operator", at: 1_800_000_000,
  candidates: [], choice: { provider: "tmdb", id: 424242, title: TITLE, via: "pick" },
};

describe("« Identification » on a sheet", () => {
  it("has its place, as high as it will be, while it is read, and no button to tap by mistake", async () => {
    const html = await sheet(undefined);
    expect(html).not.toContain("data-del=");
    expect(rows(html, "decision/awaited")).toBe(4);
    expect(rows(await sheet({ pending: [], settled: [DECISION] }), "decision")).toBe(4);
  });

  // A MEDIUM AN EARLIER VERSION FILED HAS NO DECISION: its sheet told to correct it and offered no way to.
  it("is drawn with the buttons under it once read, and offers « Corriger » where no decision is recorded", async () => {
    expect(await sheet({ pending: [], settled: [DECISION] })).toContain("data-del=");
    const none = await sheet({ pending: [], settled: [] });
    expect(none).toContain("data-del=");
    expect(rows(none, "decision")).toBe(0);
    expect(none).toContain('data-library-correct="movie:tmdb:424242"');
  });
});

describe("a placeholder with reduced motion", () => {
  it("is a fill of its own, not the start of a gradient that no longer moves", () => {
    expect(skeleton()).toContain("motion-reduce:[background-image:none]");
    expect(skeleton()).toContain("motion-reduce:bg-border");
  });
});
