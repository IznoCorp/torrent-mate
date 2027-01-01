// A follow's count of held episodes is never printed over a zero or unknown total (row 628, row 625 item 3).
//
// WHAT MAKES THIS NON-VACUOUS. Chernobyl is held with five episodes of season 1 and has no catalogue: its seasons
// read serves `aired: null`. `followFacts` summed that unknown as 0 and printed « 5/0 », which the panel then
// suffixed « épisodes »; `followFraction` printed « n/0 » for a show with nothing aired. A KNOWN total keeps its fraction.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { PanelCache } from "../../ui/panel/contract";
import { followFacts } from "./follow-facts";
import { followFraction, UNKNOWN_FRACTION } from "./follow-vocabulary";
import type { FollowSubject } from "./types";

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

const TITLE = "Chernobyl";

const show = (extra: Partial<FollowSubject>): FollowSubject => ({ title: TITLE, kind: "show", year: 2019, status: "unverified", ...extra });

/** What the panel reads of a medium nobody follows: the seasons the library holds, with the totals the answer gives. */
function cacheOf(rows: { number: number; aired: number | null; held: number }[]): PanelCache {
  const answer = {
    seasons: rows.map((row) => ({ number: row.number, episodes: row.aired, airDate: null, offCatalogue: [] })),
    owned: Object.fromEntries(rows.map((row) => [String(row.number), Array.from({ length: row.held }, (_, index) => index + 1)])),
    aired: Object.fromEntries(rows.map((row) => [String(row.number), row.aired])),
    // As the server serves them, the aired episodes being 1..aired: the held among them, and the show's tally.
    heldAired: Object.fromEntries(rows.map((row) => [String(row.number), row.aired === null ? null : Math.min(row.held, row.aired)])),
    tally: {
      aired: rows.reduce((sum, row) => sum + (row.aired ?? 0), 0),
      owned: rows.reduce((sum, row) => sum + (row.aired === null ? 0 : Math.min(row.held, row.aired)), 0),
    },
    missing: {},
  };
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

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a follow's fraction on its card", () => {
  it("says what is held in words, never « 5/0 », for a show with nothing aired", () => {
    const said = followFraction(show({ owned: 5, aired: 0 }));
    expect(said).toBe(i18next.t("common.heldEpisodes", { count: 5 }));
    expect(said).not.toContain("/");
  });

  it("keeps its dash where nothing is held and nothing is known", () => {
    expect(followFraction(show({ owned: 0, aired: 0 }))).toBe(UNKNOWN_FRACTION);
    expect(followFraction(show({}))).toBe(UNKNOWN_FRACTION);
  });

  it.each(["announced", "disabled", "verifying"])("draws no dash for a series whose first episode is ahead (%s)", (status) => {
    for (const aired of [undefined, 0]) {
      expect(followFraction(show({ status, owned: aired, aired, nextAirDate: "2027-02-11" }))).toBeNull();
    }
  });

  it("keeps its dash on a paused series whose catalogue is unknown", () => {
    expect(followFraction(show({ status: "disabled", nextAirDate: null }))).toBe(UNKNOWN_FRACTION);
  });

  it("keeps the fraction where the total is known", () => {
    expect(followFraction(show({ owned: 5, aired: 8 }))).toBe("5/8");
  });
});

describe("the follow panel's fraction", () => {
  it("says what is held in words, never « 5/0 », where a season's total is unknown", () => {
    const facts = followFacts({ title: TITLE, own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf([{ number: 1, aired: null, held: 5 }]));
    expect(facts?.fraction).toBe(i18next.t("common.heldEpisodes", { count: 5 }));
    // No season dated, no count to be outside of: the files are not said twice, in words and apart.
    expect(facts?.apart).toBe(0);
  });

  // ROW 754: a season with no total adds to NEITHER side of the fraction (the numerator counts only what the
  // denominator counts, as Incomplets does), and what it holds is said apart. It used to say « 8 épisodes en
  // médiathèque », the 5 of the undated season added to the 3 of the dated one.
  it("counts only the season with a total, and says the other's files apart", () => {
    const facts = followFacts({ title: TITLE, own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf([{ number: 1, aired: null, held: 5 }, { number: 2, aired: 8, held: 3 }]));
    expect(facts?.fraction).toBe("3/8");
    expect(facts?.apart).toBe(5);
  });

  it("keeps the fraction where every total is known", () => {
    const facts = followFacts({ title: TITLE, own: () => true, identity: { ids: { tmdb: 87108 }, kind: "show" } }, cacheOf([{ number: 1, aired: 8, held: 5 }, { number: 2, aired: 8, held: 3 }]));
    expect(facts?.fraction).toBe("8/16");
  });
});
