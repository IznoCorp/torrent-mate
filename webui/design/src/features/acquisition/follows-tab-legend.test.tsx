// The poster view says what its coloured dots mean.
//
// A member could not guess them: « on ne peut pas savoir à quoi correspondent les couleurs » (2027-01-01). french-ok: her words
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { Follow } from "./types";

const screen = vi.hoisted(() => ({ mode: "list" }));
const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: undefined }),
  useGrabNextSearch: () => ({ data: undefined }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: screen.mode, pill: "tout", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const follow = (year: Follow["year"], extra: Partial<Follow> = {}): Follow => ({
  title: "Heat",
  kind: "movie",
  year,
  status: "up_to_date",
  showStatus: null,
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 0,
  fresh: false,
  ids: { tmdb: 949 },
  poster: null,
  ...extra,
});

/** The legend's entries, tone then words, over the follows held in one display mode. */
async function legendOf(mode: string, follows: Follow[]): Promise<string[]> {
  const { FollowsTab } = await import("./follows-tab");
  screen.mode = mode;
  held.follows = follows;
  await i18next.changeLanguage("fr");
  const html = renderToStaticMarkup(createElement(FollowsTab));
  const legend = /data-part="legend">((?:<span.*?<\/span>)*)/.exec(html)?.[1] ?? "";
  return [...legend.matchAll(/data-tone="(\w+)">.*?<\/i>([^<]*)/g)].map(([, tone, said]) => `${tone}: ${said.replace(/&#x27;/g, "'")}`);
}

describe("the poster view's legend", () => {
  it("names each colour drawn, once, and no other", async () => {
    const shown = [follow(2001, { status: "pending" }), follow(2002, { title: "Ronin", status: "acquiring", ids: { tmdb: 950 } }),
      follow(2003, { title: "Collateral", status: "pending", ids: { tmdb: 951 } }), follow(2004, { title: "Thief", ids: { tmdb: 952 } })];
    const said = await legendOf("grid", shown);
    expect(said.map((one) => one.split(":")[0]).sort()).toEqual(["info", "waiting"]);
    expect(said.find((one) => one.startsWith("waiting"))).toMatch(/: \S/);
  });

  it("is not drawn where no dot is, nor in the list, whose chips say their words", async () => {
    expect(await legendOf("grid", [follow(2001)])).toEqual([]);
    expect(await legendOf("list", [follow(2001, { status: "pending" })])).toEqual([]);
  });
});
