// Row 754 (auditor [c753c4]): the follow panel says the figure Incomplets and the sheet say — held among the aired —
// and the files outside that count are said apart (§ 13). `lib/one-figure-per-media.test.ts` pins the arithmetic.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { followFacts } from "./follow-facts";
import type { SeasonsAnswer } from "../../lib/season-rows";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));


/** What the panel reads of a medium nobody follows: the seasons read, served as the layer serves it. */
function cacheOf(answer: SeasonsAnswer): PanelCache {
  return {
    held: <Result,>(key: readonly unknown[]) => {
      const text = JSON.stringify(key);
      if (key[0] === "queue") return { takeable: [], inFlight: [], blocked: [], arrivals: [] } as Result;
      if (text.includes("membership")) return { inLibrary: true, kind: "show" } as Result;
      if (text.includes("seasons")) return answer as Result;
      return (/follows|followed|incomplete/.test(text) ? [] : undefined) as Result;
    },
  } as PanelCache;
}

/** 1..n. */
const upTo = (count: number): number[] => Array.from({ length: count }, (_, index) => index + 1);

/** Seasons 1-10 catalogued, S01E01 and S10E17 the only dated episodes; 50 held of S01, 128 of S02-S09, E02 of S10. */
function showUndatedSeasons(): SeasonsAnswer {
  const held: Record<string, number[]> = { "1": upTo(50), "10": [2] };
  [53, 53, 3, 3, 3, 3, 3, 7].forEach((size, index) => { held[String(index + 2)] = upTo(size); });
  return {
    seasons: upTo(10).map((number) => ({ number, episodes: number === 10 ? 17 : 50, airDate: null, offCatalogue: [] })),
    owned: held,
    aired: { "1": 1, "2": null, "3": null, "4": null, "5": null, "6": null, "7": null, "8": null, "9": null, "10": 1 },
    // As the server serves them: S01E01 aired and held, S10E17 aired and not held.
    tally: { aired: 2, owned: 1 },
    heldAired: { "1": 1, "2": null, "3": null, "4": null, "5": null, "6": null, "7": null, "8": null, "9": null, "10": 0 },
    missing: { "1": [], "10": [17] },
  } as SeasonsAnswer;
}

/** 26 aired in S01, and the only file held is S1988E01, a season the catalogue lists with no episode. */
function showUnlistedSeason(): SeasonsAnswer {
  return {
    seasons: [
      { number: 1, episodes: 26, airDate: null, offCatalogue: [] },
      { number: 1988, episodes: 0, airDate: null, offCatalogue: [1] },
    ],
    owned: { "1988": [1] },
    aired: { "1": 26, "1988": null },
    tally: { aired: 26, owned: 0 },
    heldAired: { "1": 0, "1988": null },
    missing: { "1": upTo(26), "1988": [] },
  } as SeasonsAnswer;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("the follow panel's figure of a show whose seasons are mostly undated (Show Undated Seasons)", () => {
  it("reads 1/2, the figure Incomplets reads, not « 129 épisodes en médiathèque »", () => {
    const facts = followFacts({ title: "Show Undated Seasons", own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf(showUndatedSeasons()));
    expect(facts?.fraction).toBe("1/2");
  });

  it("counts apart what its fraction leaves out", () => {
    const facts = followFacts({ title: "Show Undated Seasons", own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf(showUndatedSeasons()));
    expect(facts?.apart).toBe(49 + 128 + 1);
  });
});

describe("the follow panel's figure of a show whose only file is in an unlisted season (Show Unlisted Season)", () => {
  it("reads 0/26, not « 1 épisode en médiathèque »", () => {
    const facts = followFacts({ title: "Show Unlisted Season", own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf(showUnlistedSeason()));
    expect(facts?.fraction).toBe("0/26");
  });

  it("counts its one file apart", () => {
    expect(followFacts({ title: "Show Unlisted Season", own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf(showUnlistedSeason()))?.apart).toBe(1);
  });
});
