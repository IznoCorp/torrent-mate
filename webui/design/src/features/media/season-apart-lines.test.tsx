// A season row never claims a cause it cannot know (row 754, correction round 1).
//
// THREE CASES, AND ONLY THREE, say what a season holds outside its count: « hors catalogue » for a season (or numbers)
// the catalogue does not list, « sans date de diffusion » for a season with no aired count — certain, none of its
// episodes is dated — and « non comptés » for held numbers beyond a KNOWN aired count, whose cause the client cannot
// know (the server serves a count of the aired episodes, not which ones; served-state P10 removes the case). Each line
// below falls when its render line in `season-list.tsx` is deleted, and no line is drawn over a season it does not
// belong to.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import "../../i18n";

vi.mock("./queued-seasons", () => ({ useQueuedSeasons: () => [] }));
vi.mock("./asked-seasons", () => ({ useAskedSeasons: () => new Map() }));
vi.mock("./season-unknown", () => ({ SeasonUnknown: () => null }));
vi.mock("./season-grab", () => ({ useAskedInFlight: () => new Set(), askForSeason: vi.fn() }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => true, holdsAny: () => true }) }));

/** What one season row of an owned show is told, and what it should say apart. */
interface Told {
  /** The season's aired count: null when none of its episodes is dated. */
  aired: number | null;
  /** The held numbers. */
  held: number[];
  /** How many held numbers lie past the catalogue, as the seasons read counts them. */
  off?: number;
  /** How many held episodes the row is told are « sans date de diffusion ». */
  undated?: number;
  /** How many held episodes the row is told are « non comptés ». */
  uncounted?: number;
}

/**
 * The lines one season row draws under itself.
 *
 * @param told What the row is handed.
 * @returns The text of each apart line it draws, by kind.
 */
async function linesOf(told: Told): Promise<{ off: string[]; undated: string[]; uncounted: string[] }> {
  const { SeasonList } = await import("./season-list");
  const html = renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(SeasonList, {
        followed: false,
        followTitle: "A show",
        title: "A show",
        sheet: { kind: "show", ids: { tvdb: 1 }, seasons: [{ number: 10, episodes: 20, airDate: null }], episodes: {} },
        sheetInFlight: false,
        failed: false,
        ownershipKnown: true,
        seasons: [[10, told.aired, told.held.length]],
        owned: { "10": told.held },
        offCatalogue: { "10": told.off ?? 0 },
        undated: told.undated === undefined ? {} : { "10": told.undated },
        uncounted: told.uncounted === undefined ? {} : { "10": told.uncounted },
        owns: true,
        catalog: [{ number: 10, episodes: 20, airDate: null }],
      }),
    ),
  );
  const part = (name: string): string[] =>
    [...html.matchAll(new RegExp(`data-part="season/${name}"[^>]*>([^<]*)<`, "g"))].map((match) => match[1]);
  return { off: part("off-catalogue"), undated: part("undated"), uncounted: part("uncounted") };
}

describe("a season row says only the cause it knows", () => {
  it("says « sans date de diffusion » for a season with no aired count, and nothing else", async () => {
    expect(await linesOf({ aired: null, held: [1, 2, 3], undated: 3 })).toEqual({
      off: [],
      undated: ["sans date de diffusion (3)"],
      uncounted: [],
    });
  });

  it("says « non comptés » for held numbers beyond a known aired count, and never « sans date »", async () => {
    expect(await linesOf({ aired: 1, held: [17], uncounted: 1 })).toEqual({
      off: [],
      undated: [],
      uncounted: ["non comptés (1)"], // french-ok: the rendered string a test asserts
    });
  });

  it("says « hors catalogue » for the numbers past the catalogue, and nothing else", async () => {
    expect(await linesOf({ aired: 20, held: [21, 22], off: 2 })).toEqual({
      off: ["hors catalogue (2)"],
      undated: [],
      uncounted: [],
    });
  });

  it("draws no line for a season whose every held episode is counted", async () => {
    expect(await linesOf({ aired: 3, held: [1, 2, 3] })).toEqual({ off: [], undated: [], uncounted: [] });
  });
});
