// A download removed from qBittorrent: its card and its journey offer the search, and its season's row the ask again.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));

const { removedSearchAction, removedSearchCardAct } = await import("./search-again-act");
const { askedSeasons } = await import("../media/asked-seasons");

const TITLE = "An Invented Show";

/**
 * A season's card standing on its download.
 *
 * @param state How the download stands.
 * @param via How its requester came to it.
 * @returns The card.
 */
const card = (state: string, via = "follow"): QueueCard => ({
  title: TITLE, kind: "show", ids: { tvdb: 41 }, season: 1, episode: null, requesters: [{ id: "a", name: "Camille", via }],
  ladder: [
    { rung: "requested", state: "done", at: 1 },
    { rung: "downloading", state: state === "running" ? "now" : "waiting", at: null, download: { state, progress: 0.4, since: 2 } },
  ],
}) as unknown as QueueCard;

const queue = (one: QueueCard) => ({ arrivals: [], inFlight: [one], blocked: [], takeable: [] }) as never;

describe("a download removed from qBittorrent", () => {
  beforeEach(() => i18next.changeLanguage("fr"));

  it("is searched again from its card and its journey, on the follow's key", () => {
    expect(removedSearchCardAct(card("removed"))).toEqual({
      label: "Chercher maintenant",
      attributes: { "data-search-again": TITLE, "data-follow-key": "tvdb:41" },
    });
    expect(removedSearchAction(card("removed"))?.target).toEqual({ "search-again": TITLE, "follow-key": "tvdb:41" });
  });

  it("offers nothing on a download paused, standing still or running, nor where the follow was removed", () => {
    for (const state of ["running", "paused", "still", "broken"]) expect(removedSearchCardAct(card(state))).toBeUndefined();
    expect(removedSearchCardAct(card("removed", "followRemoved"))).toBeUndefined();
    expect(removedSearchAction(undefined)).toBeNull();
  });

  it("leaves its season's row free to be asked again, as the server counts it missing", () => {
    expect(askedSeasons(queue(card("removed")), { title: TITLE, kind: "show", ids: { tvdb: 41 } }).get(1)?.removed).toBe(true);
    expect(askedSeasons(queue(card("paused")), { title: TITLE, kind: "show", ids: { tvdb: 41 } }).get(1)?.removed).toBeUndefined();
  });
});
