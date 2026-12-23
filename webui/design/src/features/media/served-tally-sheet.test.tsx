// Row 801: the sheet prints the tally the seasons read SERVES — the « Incomplets » row's figure — never one it crosses.
//
// WHAT MAKES THIS NON-VACUOUS. Each seasons read below serves a held-of-aired figure that differs from what the old
// client rule (« held number <= aired count ») would count from the same held numbers: 27 aired episodes scattered
// between 1 and 98 over a season held 1..41 is 13 held, not 27; held 1..6 with the sixth undated and the ninth aired is
// 5 of 6, not 6 of 6. And 278 held of 279 aired is 99 %, never the 100 % rounding drew over a missing episode.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider, type UseQueryResult } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import fr from "../../i18n/fr.json";
import type { SeasonsAnswer } from "../../lib/season-rows";

/** 1..n. */
const upTo = (count: number): number[] => Array.from({ length: count }, (_, index) => index + 1);

/** The seasons read the screen is handed, set by each test. */
let served: SeasonsAnswer;

/** A read that has landed, as the query hooks report it. */
const landed = (data: unknown) =>
  ({ isError: false, isPending: false, isFetching: false, isPlaceholderData: false, data, error: null, refetch: vi.fn() }) as unknown as UseQueryResult;

const SHEET = {
  kind: "show", title: "Corridor Talk", year: 2003, owned: true,
  ids: { tvdb: 5101 }, seasons: [{ number: 1, episodes: 28, airDate: null }], episodes: {},
};

vi.mock("@tanstack/react-router", () => ({ useParams: () => ({ provider: "tvdb", id: "5101" }) }));
vi.mock("../../lib/store-access", () => ({ useStoreContent: () => 0 }));
vi.mock("./media-hero", () => ({ MediaHero: () => null }));
vi.mock("./media-cast", () => ({ MediaCast: () => null }));
vi.mock("../acquisition/decision-block", () => ({ DecisionBlock: () => null }));
vi.mock("./queued-seasons", () => ({ useQueuedSeasons: () => [] }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("./queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./queries")>()),
  useMediaSheet: () => landed(SHEET),
  useMediaSeasons: () => landed(served),
  useFollowCompleteness: () => landed(undefined),
  useMediaFiles: () => landed(undefined),
}));

/**
 * The sheet's text, its tags turned to separators, over the seasons read `served`.
 *
 * @returns The text, each element's content between bars.
 */
async function sheetText(): Promise<string> {
  const { MediaScreen } = await import("./media-screen");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(MediaScreen, { readFollows: () => [], crossSeed: () => null }),
    ),
  );
  return html.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
}

/**
 * The value printed after a key of the library block.
 *
 * @param text The sheet's text.
 * @param key The key's label.
 * @returns The value that follows it.
 */
function valueOf(text: string, key: string): string {
  const at = text.indexOf(`|${key}|`);
  expect(at, key).toBeGreaterThanOrEqual(0);
  return text.slice(at + key.length + 2).split("|")[0];
}

// 27 aired numbers scattered between 1 and 98, 13 of them at 41 or below.
const LOW = [1, 3, 5, 7, 9, 12, 15, 19, 22, 26, 30, 33, 40];
const HIGH = [44, 47, 50, 53, 57, 60, 64, 68, 71, 75, 80, 86, 91, 98];

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the sheet of a show nobody follows prints the served tally", () => {
  it("27 aired scattered, held 1..41: « Possédés 13 », not the 27 « held number <= aired count » counts", async () => {
    served = {
      seasons: [{ number: 1, episodes: 28, airDate: null, offCatalogue: [] }],
      owned: { "1": upTo(41) },
      aired: { "1": 27 },
      tally: { aired: 27, owned: 13 },
      heldAired: { "1": 13 },
      missing: { "1": HIGH },
    };
    const text = await sheetText();
    expect(valueOf(text, fr.screens.media.ownedPlural)).toBe("13");
    expect(valueOf(text, fr.screens.media.airedEpisodes)).toBe("27");
    expect(valueOf(text, fr.screens.media.completeness)).toBe("48 %");
    // The season row: the served fraction, and the fourteen aired episodes not held.
    expect(text).toContain("|13/27|");
    expect(text).toContain("|14 manquants|"); // french-ok: the rendered chip
  });

  it("one aired episode with no file: incomplete, « Complétude » not 100 %, and the missing one named by its number", async () => {
    served = {
      seasons: [{ number: 1, episodes: 8, airDate: null, offCatalogue: [] }],
      owned: { "1": upTo(6) },
      aired: { "1": 6 },
      tally: { aired: 6, owned: 5 },
      heldAired: { "1": 5 },
      missing: { "1": [9] },
    };
    const text = await sheetText();
    expect(valueOf(text, fr.screens.media.ownedPlural)).toBe("5");
    expect(valueOf(text, fr.screens.media.completeness)).toBe("83 %");
    expect(text).toContain("|5/6|");
    expect(text).toContain("|1 manquant|"); // french-ok: the rendered chip
    // « Manquants » names the aired episode not held (E09), never E01 — the first of « 1..aired minus held ».
    expect(text).toContain("Manquants : E09"); // french-ok: the rendered list
    expect(text).not.toContain("Manquants : E01"); // french-ok: the rendered list
  });

  it("278 held of 279 aired reads 99 %, never the 100 % rounding drew", async () => {
    served = {
      seasons: [{ number: 1, episodes: 279, airDate: null, offCatalogue: [] }],
      owned: { "1": upTo(279).filter((one) => one !== 140) },
      aired: { "1": 279 },
      tally: { aired: 279, owned: 278 },
      heldAired: { "1": 278 },
      missing: { "1": [140] },
    };
    expect(valueOf(await sheetText(), fr.screens.media.completeness)).toBe("99 %");
  });

  it("nothing aired missing reads 100 %", async () => {
    served = {
      seasons: [{ number: 1, episodes: 4, airDate: null, offCatalogue: [] }],
      owned: { "1": upTo(4) },
      aired: { "1": 4 },
      tally: { aired: 4, owned: 4 },
      heldAired: { "1": 4 },
      missing: { "1": [] },
    };
    expect(valueOf(await sheetText(), fr.screens.media.completeness)).toBe("100 %");
  });
});
