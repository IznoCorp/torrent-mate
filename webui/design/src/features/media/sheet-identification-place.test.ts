// The sheet keeps the place of « Identification » while it is read, below its facts and its acts.
//
// WHAT MAKES THIS NON-VACUOUS. The real screen and the real block, over a cache that holds the decisions or does not
// yet: the block, standing above the buttons, came after them and pushed them down under the finger.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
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
  useMediaSheet: () => read.sheet,
}));

/** What the medium's own read answers, held for the mock. */
const held = { kind: "movie", title: TITLE, year: 2031, owned: true, ids: { tmdb: 424242 } };
const read = { sheet: landed(held) };

/** What the act that opened the sheet carried of the medium: never whether the library holds it. */
const CARRIED = { kind: "movie", title: TITLE, ids: { tmdb: 424242 } };

/** The same read, still out. */
const out = (data?: unknown) =>
  ({ ...landed(data), isPending: data === undefined, isFetching: true, isPlaceholderData: data !== undefined }) as UseQueryResult;

beforeEach(() => { read.sheet = landed(held); });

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
  it("has its place, as high as it will be, while it is read, below the facts and the acts", async () => {
    const html = await sheet(undefined);
    expect(rows(html, "decision/awaited")).toBe(4);
    expect(rows(await sheet({ pending: [], settled: [DECISION] }), "decision")).toBe(4);
    // THE ENGINE SETTLES IT ON AN OPEN SHEET: above them, it pushed what was being read or tapped.
    for (const drawn of [html, await sheet({ pending: [], settled: [DECISION] })]) {
      expect(drawn.indexOf("data-del=")).toBeGreaterThan(-1);
      expect(drawn.search(/data-part="decision(\/awaited)?"/)).toBeGreaterThan(drawn.indexOf("data-del="));
    }
  });

  // A MEDIUM AN EARLIER VERSION FILED HAS NO DECISION: its sheet told to correct it and offered no way to.
  it("is drawn with its buttons once read, and offers « Corriger » where no decision is recorded", async () => {
    expect(await sheet({ pending: [], settled: [DECISION] })).toContain("data-del=");
    const none = await sheet({ pending: [], settled: [] });
    expect(none).toContain("data-del=");
    expect(rows(none, "decision")).toBe(0);
    expect(none).toContain('data-library-correct="movie:tmdb:424242"');
  });

  // THE DECISIONS ARE IN THE CACHE BEFORE THE SHEET OF ANOTHER MEDIUM: « Corriger » stood there for the time of that
  // read, then left the sheet of one the library does not hold.
  it("offers « Corriger » only once it is known whether the library holds the medium, its place kept", async () => {
    const decided = { pending: [], settled: [DECISION] };
    read.sheet = out(CARRIED);
    const html = await sheet(decided);
    expect(rows(html, "decision")).toBe(4);
    expect(html).not.toMatch(/data-(decision|library)-correct/);
    expect(html).toContain('data-part="decision/correct-awaited"');
    read.sheet = landed({ ...held, owned: false });
    expect(await sheet(decided)).not.toMatch(/data-(decision|library)-correct|correct-awaited/);
    read.sheet = landed(held);
    expect(await sheet(decided)).toContain('data-library-correct="movie:tmdb:424242"');
  });

  it("offers it at once on a medium still in the staging, whatever the library holds", async () => {
    read.sheet = out(CARRIED);
    expect(await sheet({ pending: [], settled: [{ ...DECISION, mediaId: "staged-7" }] })).toContain("data-decision-correct");
  });

  it("offers it where the medium could not be read: its decision says what to correct", async () => {
    read.sheet = { ...out(CARRIED), isError: true, isPlaceholderData: false, isFetching: false, error: new Error("out") } as unknown as UseQueryResult;
    expect(await sheet({ pending: [], settled: [DECISION] })).toContain("data-decision-correct");
  });
});

describe("a placeholder with reduced motion", () => {
  it("is a fill of its own, not the start of a gradient that no longer moves", () => {
    expect(skeleton()).toContain("motion-reduce:[background-image:none]");
    expect(skeleton()).toContain("motion-reduce:bg-border");
  });
});
