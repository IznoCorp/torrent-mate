// The pill over « Suivis » counts a list that was read, never one still on its way: « Tout 0 » stood over the loading
// face and said that nothing was followed. And the card of a series only announced draws no lone « — ».
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: undefined as unknown[] | undefined, mode: "list", desktop: false }));
vi.mock("../../lib/desktop", () => ({ useDesktop: () => held.desktop }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: undefined }),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: held.mode, pill: "all", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const announced: Follow = {
  title: "Northern Reach",
  kind: "show",
  year: 2027,
  status: "announced",
  showStatus: null,
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 0,
  fresh: false,
  ids: { tvdb: 900101 },
  poster: null,
  aired: 0,
  owned: 0,
};

/** The tab's markup over what the read answered, `undefined` while it is out. */
async function markup(follows: Follow[] | undefined, mode = "list"): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  Object.assign(held, { follows, mode });
  await i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab));
}

describe("the count of the « Suivis » pill", () => {
  it("is not said before the list is read", async () => {
    expect(await markup(undefined)).not.toContain("pill/select-count");
  });

  it("is said once it is, a zero included", async () => {
    expect(await markup([])).toMatch(/pill\/select-count"[^>]*>0</);
    expect(await markup([announced])).toMatch(/pill\/select-count"[^>]*>1</);
  });
});

describe("an announced series", () => {
  it.each(["list", "grid"])("draws no lone dash (%s)", async (mode) => {
    const text = (await markup([announced], mode)).replace(/<[^>]*>/g, "|");
    expect(text).toContain("Northern Reach");
    expect(text).not.toMatch(/\|\s*—\s*\|/);
  });
});

describe("the empty list's sentence", () => {
  it("names the button where the window draws it", async () => {
    expect(await markup([])).toContain("en bas à droite");
    held.desktop = true;
    const wide = (await markup([])).replace(/<[^>]*>|&lt;[^&]*&gt;/g, "");
    held.desktop = false;
    expect(wide).toContain("Le bouton Ajouter, en haut à droite");
  });
});
