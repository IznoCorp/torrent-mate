// The follow sheet names the next search the server states, the way the follows line does.
//
// A release found and not taken is taken at the scheduler's next pass. The hour comes from the server's
// `nextSearch`; on dev the server answers `nextSearch: null` beside a cadence, and a sheet that derived the hour
// from the cadence named a search that never runs. The clock is pinned so that the cadence's next slot (15 h 20
// from 12:00) differs from the instant the server states (9 h 45): a develop sheet that reads the cadence fails.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import { producerFor, type PanelCache } from "../../ui/panel/contract";
import type { FollowFacts } from "./follow-facts";
import type { AcquisitionStatus } from "./queries";
import { acquisitionStatusQuery } from "./queries";
import "./panel-follow";

const facts = vi.hoisted(() => ({ value: null as unknown }));

vi.mock("./follow-facts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./follow-facts")>()),
  followFacts: () => facts.value,
}));

/** A found-not-taken follow's facts: the sheet has its identity and its seasons, and the release is takeable. */
function foundNotTaken(): FollowFacts {
  return {
    follow: { title: "Kyma", kind: "movie", status: "pending", year: 2026, requesters: undefined, ids: { tmdb: 1 }, poster: null } as never,
    seasons: [],
    seasonsPending: false, catalogue: null,
    isFilm: true,
    incomplete: false,
    isFollowed: true,
    inLibrary: false,
    stage: null,
    toTake: true,
    toResolve: false,
    plexMatch: false,
    tunnelError: false,
    failures: [],
    closure: null,
    setAside: false,
    hasSheet: true,
  } as unknown as FollowFacts;
}

/** A cache that holds the schedule and nothing else the sheet reads. */
function cacheWith(status: AcquisitionStatus): PanelCache {
  return {
    held: <Result,>(key: readonly unknown[]) =>
      JSON.stringify(key) === JSON.stringify(acquisitionStatusQuery.queryKey) ? (status as unknown as Result) : undefined,
  };
}

/** Every word the sheet draws, as one string. */
function sheetWords(status: AcquisitionStatus): string {
  const descriptor = producerFor("media")?.("follow:kyma", cacheWith(status));
  if (!descriptor) throw new Error("the follow sheet has no descriptor");
  return JSON.stringify(descriptor);
}

describe("the follow sheet's next search", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 7, 10, 12, 0));
    facts.value = foundNotTaken();
    void i18next.changeLanguage("fr");
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("names no search when the server schedules none, even though the cadence is set", () => {
    const words = sheetWords({ cadence: "20 3,15 * * *", nextSearch: null, runState: null });
    expect(words).toContain(i18next.t("panels.follow.foundNoNextPass"));
    expect(words).not.toContain(i18next.t("panels.follow.foundNextPassAt", { at: "15\u00a0h\u00a020" }));
  });

  it("names the hour the server states, not the cadence's next slot", () => {
    const at = new Date(2026, 7, 10, 9, 45).toISOString();
    const words = sheetWords({ cadence: "20 3,15 * * *", nextSearch: at, runState: null });
    expect(words).toContain(i18next.t("panels.follow.foundNextPassAt", { at: "9\u00a0h\u00a045" }));
    expect(words).not.toContain("15\u00a0h\u00a020");
  });

  it("never says that nothing was found over a release found", () => {
    Object.assign((facts.value as FollowFacts).follow, { searches: 18 });
    const words = sheetWords({ cadence: "20 3,15 * * *", nextSearch: null, runState: null });
    expect(words).toContain(i18next.t("panels.follow.foundNoNextPass"));
    expect(words).not.toContain(i18next.t("surfaces.card.searchVerdictBare"));
    expect(words).not.toContain(i18next.t("screens.acquisition.nextSearchNone"));
  });
});

describe("the follow sheet while its follow is searched", () => {
  it("says the search is under way, never the next pass's hour", () => {
    void i18next.changeLanguage("fr");
    facts.value = {
      ...foundNotTaken(), toTake: false,
      follow: {
        title: "Kyma", kind: "movie", status: "acquiring", year: 2026, ids: { tmdb: 1 }, poster: null,
        askCounts: { foundNothing: 0, allFiltered: 0, inconclusive: 0, notSearched: 1 }, searchUnderWay: "running",
      },
    };
    const words = sheetWords({ cadence: "20 3,15 * * *", nextSearch: new Date(2030, 0, 1, 3, 40).toISOString(), runState: null });
    expect(words).toContain(i18next.t("surfaces.ladder.rungsInProgress.searched").slice(1));
    expect(words).not.toContain(i18next.t("screens.acquisition.nextSearch", { at: "3\u00a0h\u00a040" }));
  });
});
