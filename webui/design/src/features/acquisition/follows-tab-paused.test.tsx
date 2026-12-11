// Row 410 (D13): a list whose only follows are paused never says it holds none.
//
// The tab folds a paused follow under « En pause », outside the list, and the empty note it drew when the list
// was empty said « Aucun suivi. » right above « En pause 1 ». Rendered, not unit-tested on a helper: only the tab
// draws the note and the fold together.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: undefined }),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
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

/** The tab's visible text over the follows held. */
async function textOf(follows: Follow[]): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = follows;
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab)).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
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
