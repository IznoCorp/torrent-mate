// Row 410 (D13): a list holding follows never says it holds none — every one paused, or a pill hiding the active ones.
//
// The tab folds a paused follow under « En pause », outside the list, and the empty note it drew when the list
// was empty said « Aucun suivi. » right above « En pause 1 ». Rendered, not unit-tested on a helper: only the tab
// draws the note and the fold together.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { FOLLOW_FILTERS } from "./follow-order";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[], pill: "", filter: "" }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: undefined }),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: held.pill, filter: held.filter }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const paused: Follow = {
  title: "The Rookie",
  kind: "show",
  year: 2018,
  status: "disabled",
  showStatus: "Continuing",
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 0,
  fresh: false,
  ids: { tvdb: 350665 },
  poster: null,
};

const active: Follow = { ...paused, title: "Silo", year: 2023, status: "acquiring", ids: { tvdb: 403245 } };

/**
 * The tab's visible text over the follows held, under a pill.
 *
 * @param follows The follows the read answers.
 * @param pill The pill chosen, the first by default.
 * @returns The text, its tags dropped and its spaces folded.
 */
async function textOf(follows: Follow[], pill: string = FOLLOW_FILTERS[0]): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = follows;
  held.pill = pill;
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab)).replace(/<[^>]*>/g, " ").replace(/[ \n]+/g, " ");
}

describe("a list whose only follows are paused", () => {
  it("never says it holds no follow, and says they are paused", async () => {
    const text = await textOf([paused]);
    expect(text).not.toContain(i18next.t("screens.acquisition.emptyNoFollows"));
    expect(text).toContain(i18next.t("screens.acquisition.emptyAllPaused"));
  });

  it("still says it holds none when it holds none", async () => {
    expect(await textOf([])).toContain(i18next.t("screens.acquisition.emptyNoFollows"));
  });
});

describe("a list holding active and paused follows", () => {
  it("draws the active ones under the first pill, and no empty note", async () => {
    const text = await textOf([active, paused]);
    expect(text).toContain("Silo");
    expect(text).not.toContain(i18next.t("screens.acquisition.emptyNoFollows"));
    expect(text).not.toContain(i18next.t("screens.acquisition.emptyAllPaused"));
  });

  it("never says it holds no follow when the pill hides every active one", async () => {
    const text = await textOf([active, paused], "movies");
    expect(text).not.toContain(i18next.t("screens.acquisition.emptyNoFollows"));
    expect(text).toContain(i18next.t("screens.acquisition.emptyPill", { pill: i18next.t("screens.acquisition.pillMovies") }));
  });
});

describe("what is folded under « En pause »", () => {
  const film: Follow = { ...paused, title: "Autumn Quarry", kind: "movie", ids: { tmdb: 7 } };
  const PAUSED = i18next.t("screens.acquisition.followsPaused", { lng: "fr" });

  it("counts and holds the paused follows of the pill in force alone", async () => {
    expect(await textOf([active, paused, film])).toContain(`${PAUSED} 2`);
    const series = await textOf([active, paused, film], "series");
    expect(series).toContain(`${PAUSED} 1`);
    expect(series).not.toContain("Autumn Quarry");
  });

  it("follows the name searched, and never says that none has it", async () => {
    held.filter = "rookie";
    try {
      const text = await textOf([active, paused, film]);
      expect(text).toContain(`${PAUSED} 1`);
      expect(text).not.toContain("Autumn Quarry");
      expect(text).toContain(i18next.t("screens.acquisition.emptyOnlyPaused"));
      expect(text).not.toContain(i18next.t("screens.acquisition.emptyFilterBody", { count: 3 }).trim());
      held.filter = "silo";
      expect(await textOf([active, paused, film])).not.toContain(PAUSED);
    } finally {
      held.filter = "";
    }
  });

  it("stands in the order the list is sorted by", async () => {
    const text = await textOf([paused, film]);
    expect(text.indexOf("Autumn Quarry")).toBeLessThan(text.indexOf("The Rookie"));
  });
});

describe("a name filter that keeps nothing", () => {
  it("says one whole sentence, for one follow and for several", async () => {
    held.filter = "zzz";
    try {
      // The note broke its own sentence in three lines, « Sur vos / 1 / suivis », its figure drawn as a block.
      expect(await textOf([active])).toContain(i18next.t("screens.acquisition.emptyFilterBody", { count: 1 }).trim());
      expect(await textOf([active, paused])).toContain(i18next.t("screens.acquisition.emptyFilterBody", { count: 2 }).trim());
    } finally {
      held.filter = "";
    }
  });
});
