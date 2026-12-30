// Row 817: the swipe action of a follow's row says which way it toggles.
//
// Under « En pause » the row's action read « Pause » (a film's « Ne plus chercher »), the label of an active
// follow, while a tap on it resumes the follow. Rendered, not unit-tested on a helper: only the tab draws the row.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import FR from "../../i18n/fr.json";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: undefined }),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

// THE WORDS ARE READ FROM THE RESOURCES, never retyped: what is under test is which key each status draws.
const WORDS = FR.screens.acquisition;

const show: Follow = {
  title: "The Quiet Tin Orchard",
  kind: "show",
  year: 2021,
  status: "pending",
  showStatus: "Continuing",
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 0,
  fresh: false,
  ids: { tvdb: 424242 },
  poster: null,
};

const film: Follow = { ...show, title: "A Harbour of Paper Lanterns", kind: "movie", year: 2024, showStatus: null, ids: { tmdb: 515151 } };

/**
 * What the pause action of one follow's row says, and what it carries.
 *
 * @param follow The follow the read answers, alone.
 * @returns The action's words and the verb it carries.
 */
async function pauseAction(follow: Follow): Promise<{ words: string; verb: string | undefined }> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = [follow];
  await i18next.changeLanguage("fr");
  const markup = renderToStaticMarkup(createElement(FollowsTab));
  const button = /<button[^>]*data-action="pause"[^>]*>(.*?)<\/button>/s.exec(markup);
  if (button === null) throw new Error("the row draws no pause action");
  return {
    words: button[1].replace(/<svg.*?<\/svg>/gs, "").replace(/<[^>]*>/g, "").trim(),
    verb: /data-swipeact="([^"]*)"/.exec(button[0])?.[1],
  };
}

describe("the pause action of a follow's row", () => {
  it("reads « Pause » on an active show and « Reprendre » on a paused one", async () => {
    expect((await pauseAction(show)).words).toBe(WORDS.swipePause);
    expect((await pauseAction({ ...show, status: "disabled" })).words).toBe(WORDS.swipeResume);
  });

  it("reads « Ne plus chercher » on an active film and « Reprendre » on a paused one", async () => {
    expect((await pauseAction(film)).words).toBe(WORDS.swipeStopSearching);
    expect((await pauseAction({ ...film, status: "disabled" })).words).toBe(WORDS.swipeResume);
  });

  it("says another thing paused than active, for each kind", () => {
    expect(WORDS.swipeResume).not.toBe(WORDS.swipePause);
    expect(WORDS.swipeResume).not.toBe(WORDS.swipeStopSearching);
  });

  it("carries the same verb in both states: only the words move", async () => {
    expect((await pauseAction({ ...show, status: "disabled" })).verb).toBe((await pauseAction(show)).verb);
  });
});

// ONE PERSON'S PAUSE WAS SAID BY NOTHING where the follow goes on for others: her line read like theirs (2026-12-30).
describe("the row of a follow the account paused for itself", () => {
  const LAURA = { id: "b", name: "Laura" };
  const shared: Follow = { ...show, requesters: [{ id: "a", name: "Camille" }, LAURA], keptGoingBy: [LAURA], paused: false };

  /** The row's markup, for this follow alone. */
  async function rowOf(follow: Follow): Promise<string> {
    const { FollowsTab } = await import("./follows-tab");
    held.follows = [follow];
    await i18next.changeLanguage("fr");
    return renderToStaticMarkup(createElement(FollowsTab));
  }

  it("says so, and offers to resume it", async () => {
    const markup = await rowOf({ ...shared, ownPaused: true });
    expect(markup).toContain(FR.surfaces.card.pausedOwn);
    expect(markup.match(new RegExp(FR.panels.follow.resumeOwn, "g"))).toHaveLength(2);
    expect(markup.match(/data-pause-own="The Quiet Tin Orchard\|false"/g)).toHaveLength(2);
  });

  it("says nothing of it on another's line", async () => {
    const markup = await rowOf({ ...shared, ownPaused: false });
    expect(markup).not.toContain(FR.surfaces.card.pausedOwn);
    expect(markup).not.toContain(FR.panels.follow.resumeOwn);
  });
});
