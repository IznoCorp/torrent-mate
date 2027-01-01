// WHILE A FOLLOW IS SEARCHED ITS CARD SAYS SO, never the next pass's hour. THE FOLLOW SAYS IT ITSELF: read off the
// queue's cards, which land after it, the card promised 3 h 40 to a search under way for up to 1.8 s.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: "40 3 * * *" }),
  useGrabNextSearch: () => ({ data: new Date(2030, 11, 23, 3, 40).toISOString() }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const follow: Follow = {
  title: "Shogun", kind: "show", year: 2024, status: "acquiring", showStatus: "Continuing", addedAt: 1_700_000_000,
  nextAirDate: null, searches: 0, fresh: true, ids: { tvdb: 392367 }, poster: null,
  askCounts: { foundNothing: 0, allFiltered: 0, inconclusive: 0, notSearched: 2 },
} as unknown as Follow;

/** The tab's visible text, its spaces plain. */
async function textOf(one: Follow): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = [one];
  return plain(renderToStaticMarkup(createElement(FollowsTab, {})).replace(/<[^>]*>/g, " "));
}
const plain = (text: string) => text.replace(/\s+/g, " ");

describe("what a follow's card says of its next search while it is searched", () => {
  beforeAll(async () => { await i18next.changeLanguage("fr"); });
  const nextHour = () => plain(i18next.t("screens.acquisition.nextSearch", { at: "3 h 40" }));
  const underWay = () => i18next.t("surfaces.ladder.rungsInProgress.searched").slice(1);

  it("says the search is under way, never an hour", async () => {
    const text = await textOf({ ...follow, searchUnderWay: "running" });
    expect(text).toContain(underWay());
    expect(text).not.toContain(nextHour());
  });

  it("says it waits its turn while its pass is queued", async () => {
    const text = await textOf({ ...follow, searchUnderWay: "waiting" });
    expect(text).toContain(plain(i18next.t("screens.media.seasonWaitingOnPipeline")));
    expect(text).not.toContain(nextHour());
  });

  it("names the hour where nothing searches it", async () => {
    const text = await textOf(follow);
    expect(text).toContain(nextHour());
    expect(text).not.toContain(underWay());
  });
});
