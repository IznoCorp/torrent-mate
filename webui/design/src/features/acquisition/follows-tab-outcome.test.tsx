// What the Suivis header and a pending follow's card say follows what the server serves (row 615, findings 1, 3, 6).
//
// The header promised « 2 fois par jour, à 3 h 40 et 15 h 40 » while the cards said no search is scheduled; every
// pending follow said « Aucune release conforme au profil. » whatever its outcome; a follow never searched said
// « 0 recherche ». Rendered, not unit-tested on a helper: only the tab draws the header and the cards together.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow } from "./types";
import { cadenceSentence } from "./follow-vocabulary";

const CADENCE = "40 3,15 * * *";
const schedule = vi.hoisted(() => ({ nextSearch: null as string | null | undefined }));
const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: "40 3,15 * * *" }),
  useGrabNextSearch: () => ({ data: schedule.nextSearch }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const pending: Follow = {
  title: "LOLA",
  kind: "movie",
  year: 2022,
  status: "pending",
  showStatus: null,
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 5,
  fresh: false,
  ids: { tmdb: 941019 },
  poster: null,
};

/** The tab's visible text with these follows held and this next fire served. */
async function textOf(follows: Follow[], nextSearch: string | null | undefined): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  schedule.nextSearch = nextSearch;
  held.follows = follows;
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab)).replace(/<[^>]*>/g, " ").replace(/[ \n]+/g, " ");
}

describe("the Suivis header's cadence sentence", () => {
  it("says the automatic search is stopped where the server schedules no next search", async () => {
    const text = await textOf([pending], null);
    expect(text).toContain(i18next.t("screens.acquisition.cadenceStopped"));
    expect(text).not.toContain(cadenceSentence(CADENCE));
  });

  it("says the hours where a next search is scheduled", async () => {
    const text = await textOf([pending], new Date(2026, 7, 10, 15, 40).toISOString());
    expect(text).toContain(cadenceSentence(CADENCE));
    expect(text).not.toContain(i18next.t("screens.acquisition.cadenceStopped"));
  });

  it("says neither while the next search is not read yet", async () => {
    const text = await textOf([pending], undefined);
    expect(text).not.toContain(i18next.t("screens.acquisition.cadenceStopped"));
    expect(text).not.toContain(cadenceSentence(CADENCE));
  });
});

describe("what a pending follow says of its last search", () => {
  const none = i18next.t("screens.acquisition.noConformRelease");

  it("says no release passes the profile only where the server says releases exist", async () => {
    expect(await textOf([{ ...pending, allFiltered: true }], null)).toContain(none);
  });

  it("says nothing was found, never that the profile rejects, for a search that found nothing", async () => {
    const text = await textOf([pending], null);
    expect(text).toContain(i18next.t("surfaces.card.searchVerdictBare"));
    expect(text).not.toContain(none);
  });

  // Review finding 2: a search the trackers did not answer (an outage, a broken key) found nothing to report.
  it("says the search concluded nothing, never « rien trouvé », where the server says it was inconclusive", async () => {
    const text = await textOf([{ ...pending, searchInconclusive: true }], null);
    expect(text).toContain(i18next.t("screens.acquisition.searchInconclusive"));
    expect(text).not.toContain(i18next.t("surfaces.card.searchVerdictBare"));
    expect(text).not.toContain(none);
  });

  it("says the profile rejects where releases exist, even if another row was inconclusive", async () => {
    const text = await textOf([{ ...pending, allFiltered: true, searchInconclusive: true }], null);
    expect(text).toContain(none);
    expect(text).not.toContain(i18next.t("screens.acquisition.searchInconclusive"));
  });

  it("says it was not searched yet for a follow no search ran for", async () => {
    const text = await textOf([{ ...pending, searches: 0 }], null);
    expect(text).toContain(i18next.t("screens.acquisition.notSearchedYet"));
    expect(text).not.toContain(none);
  });
});

describe("the count of searches on a follow's card", () => {
  it("prints the count where a search ran", async () => {
    expect(await textOf([pending], null)).toContain(i18next.t("screens.acquisition.searchesMany", { count: 5 }));
  });

  it("prints no « 0 recherche » for a follow no search ran for", async () => {
    const text = await textOf([{ ...pending, searches: 0 }], null);
    expect(text).not.toContain(i18next.t("screens.acquisition.searchesOne", { count: 0 }));
    expect(text).not.toContain(i18next.t("screens.acquisition.searchesMany", { count: 0 }));
  });
});
