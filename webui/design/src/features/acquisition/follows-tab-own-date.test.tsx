// A follow held with others dates it as the reader's own ask, and says so.
//
// WHAT MAKES THIS NON-VACUOUS. Two accounts read two dates on one follow: each its own ask. « suivi depuis le »
// did not say whose date it was. Rendered whole, with and without another follower.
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

const follow = (followers: { id: string; name: string }[]): Follow => ({
  title: "Nebula", kind: "show", year: 2024, status: "up_to_date", showStatus: null, addedAt: 1_700_000_000,
  nextAirDate: null, searches: 0, fresh: false, ids: { tmdb: 949 }, poster: null,
  requesters: followers.map((one) => ({ ...one, removed: false })),
} as unknown as Follow);

/** The tab's visible text over the follows held. */
async function textOf(follows: Follow[]): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = follows;
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab)).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

describe("whose date a follow says", () => {
  it("is the reader's when others follow it too", async () => {
    const text = await textOf([follow([{ id: "a", name: "Ada" }, { id: "b", name: "Bela" }])]);
    expect(text).toContain("suivi par vous depuis le ");
  });

  it("is not said when nobody else follows it", async () => {
    const text = await textOf([follow([{ id: "a", name: "Ada" }])]);
    expect(text).toContain("suivi depuis le ");
    expect(text).not.toContain("suivi par vous");
  });
});
