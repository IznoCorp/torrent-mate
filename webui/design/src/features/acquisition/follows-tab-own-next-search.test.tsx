// A follow's card says the date its OWN rows are searched, not the scheduler's next fire (row 611, § 13).
//
// WHAT MAKES THIS NON-VACUOUS. The Dick Van Dyke Show's card read « Prochaine recherche à 3 h 40 » while its row
// was searched a week ago and its cold-tier back-off ran to the 25th: the pass fires at 3 h 40 and skips the row.
// The engine serves `nextSearchAt` from the same tiers the pass reads; the card says it when it falls after the
// next fire, and the fire's slot otherwise.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { dayOf, timeOfDay } from "../../lib/clock";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ follows: [] as unknown[] }));

vi.mock("./queries", () => ({
  useFollows: () => ({ data: held.follows, error: null, isError: false }),
  useGrabCadence: () => ({ data: "20 3,15 * * *" }),
  useGrabNextSearch: () => ({ data: new Date(2026, 11, 23, 3, 40).toISOString() }),
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "", followMode: "list", pill: "tout", filter: "" }),
  useStoreContent: () => 0,
}));
vi.mock("../../lib/account", () => ({
  useRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const THE_25TH = Math.floor(new Date(2026, 11, 25, 3, 40).getTime() / 1000);
const TONIGHT = Math.floor(new Date(2026, 11, 23, 3, 10).getTime() / 1000);

const show = (nextSearchAt?: number): Follow => ({
  title: "The Dick Van Dyke Show",
  kind: "show",
  year: 1961,
  status: "pending",
  showStatus: "Ended",
  addedAt: 1_700_000_000,
  nextAirDate: null,
  searches: 4,
  fresh: false,
  ids: { tvdb: 77041 },
  poster: null,
  ...(nextSearchAt === undefined ? {} : { nextSearchAt }),
});

/** The tab's visible text, with one pending show held. */
async function textOf(follow: Follow): Promise<string> {
  const { FollowsTab } = await import("./follows-tab");
  held.follows = [follow];
  void i18next.changeLanguage("fr");
  return renderToStaticMarkup(createElement(FollowsTab)).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
}

describe("the next search a follow's card names", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 22, 21, 0));
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("names the follow's own date, not the fire that skips it, when its rows are due after the fire", async () => {
    const text = await textOf(show(THE_25TH));
    expect(text).toContain(i18next.t("screens.acquisition.nextSearchOn", { day: dayOf(THE_25TH) }));
    expect(text).not.toContain(i18next.t("screens.acquisition.nextSearch", { at: "3 h 40" }));
  });

  it("names the hour of the follow's own date when it is today", async () => {
    vi.setSystemTime(new Date(2026, 11, 25, 0, 5));
    const text = await textOf(show(THE_25TH));
    expect(text).not.toContain(i18next.t("screens.acquisition.nextSearchOn", { day: dayOf(THE_25TH) }));
    expect(text).toContain(i18next.t("screens.acquisition.nextSearch", { at: timeOfDay(THE_25TH) }).replace(/\s+/g, " "));
  });

  it("names the fire's slot when the follow's rows are due by then, or the engine names no date", async () => {
    for (const follow of [show(TONIGHT), show()]) {
      const text = await textOf(follow);
      expect(text).toContain(i18next.t("screens.acquisition.nextSearch", { at: "3 h 40" }));
      expect(text).not.toContain(i18next.t("screens.acquisition.nextSearchOn", { day: dayOf(THE_25TH) }));
    }
  });
});
