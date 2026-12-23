// Each card opens its own panel, by the id it serves; a follow reopens by its key, never by a title
// (served-state P2, DESIGN § 3.2).
//
// WHAT MAKES THIS NON-VACUOUS. Chernobyl's shape (row 674): two shows share the title « Chernobyl ».
// The first one's follow was removed, and its filed season is still seeding. The second is followed,
// and its episode is in flight. Each card's panel is opened as a tap opens it: by the `data-panel` its
// own markup carries, routed to the producer its kind names. The two panels must differ — the stage,
// whether it is followed, the follow's key its acts carry. An address read off the title opens the first
// card of that title twice, and both cards draw the same panel.
// The reopen holders are the ones the addressed-panel table asks: `follow:<title>` is held by no one,
// and `follow:<provider>:<id>` by the follow carrying that key.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { QueueCard } from "../../lib/engine-queue";
import { holderFor, producerFor, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { queueKey, stagingKey } from "../../lib/queue";
import { membershipQuery } from "../../lib/membership";
import { followsQuery, incompleteShowsQuery } from "./queries";
import { mediumCardMarkup } from "./card-markup";
import "./panel-follow";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: { isOpen: () => false, redraw: () => undefined },
  screens: undefined, toast: undefined, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }) },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => ({ known: true, id: "a", forbidden: [], holds: () => true, holdsAny: () => true }),
}));

const TITLE = "Chernobyl";

/** The first show's filed season, still seeding: its follow removed, every rung passed. */
const filed = {
  title: TITLE, kind: "show", ids: { tvdb: 1 }, poster: null, season: 1, episode: null,
  journeyId: "tunnel-filed", acquisitionId: "wanted-filed", mediaId: null,
  ladder: [{ rung: "verified", state: "done", reason: null, at: 1 }],
} as unknown as QueueCard;

/** The second show of that title, followed, its episode in flight. */
const flying = {
  title: TITLE, kind: "show", ids: { tvdb: 2 }, poster: null, season: 1, episode: 3,
  journeyId: "tunnel-flying", acquisitionId: "wanted-flying", mediaId: null,
  ladder: [{ rung: "downloading", state: "current", reason: null, at: 1 }],
} as unknown as QueueCard;

/** The second show's follow, the only one served: the first show's was removed. */
const follow = { title: TITLE, kind: "show", status: "pending", year: 2019, ids: { tvdb: 2 }, poster: null };

/** A followed film still searching: its one card waits to be taken, no tunnel yet. */
const SEARCHING = "Searching";
const waiting = {
  title: SEARCHING, kind: "movie", ids: { tmdb: 3 }, poster: null, season: null, episode: null,
  journeyId: null, acquisitionId: "wanted-searching", mediaId: null,
  ladder: [{ rung: "wanted", state: "current", reason: null, at: 1 }],
} as unknown as QueueCard;
const searchingFollow = { title: SEARCHING, kind: "movie", status: "pending", year: 2026, ids: { tmdb: 3 }, poster: null };

/** What the cache holds: the cards in the queue, the follows, no title in the library. */
const answers = new Map<string, unknown>([
  [JSON.stringify(queueKey("")), { takeable: [waiting], inFlight: [flying], blocked: [], arrivals: [filed] }],
  [JSON.stringify(stagingKey("")), { stuck: [], moving: [], settled: [] }],
  [JSON.stringify(followsQuery().queryKey), [follow, searchingFollow]],
  [JSON.stringify(membershipQuery(TITLE).queryKey), { inLibrary: false, kind: "show" }],
  [JSON.stringify(membershipQuery(SEARCHING).queryKey), { inLibrary: false, kind: "movie" }],
  [JSON.stringify(incompleteShowsQuery.queryKey), []],
]);
const cache = { held: (key: readonly unknown[]) => answers.get(JSON.stringify(key)) } as unknown as PanelCache;

/**
 * The panel a card's tap opens: the address its markup carries, routed to the producer its kind names.
 *
 * @param card The card tapped.
 * @returns The address and the descriptor it produces.
 */
function tapped(card: QueueCard): { address: string; panel: PanelDescriptor | null } {
  const address = /data-panel="([^"]*)"/.exec(mediumCardMarkup(card))?.[1] ?? "";
  const at = address.indexOf(":");
  return { address, panel: producerFor(address.slice(0, at))?.(address.slice(at + 1), cache) ?? null };
}

/** Every act target a descriptor carries. */
function targets(panel: PanelDescriptor | null): Record<string, string>[] {
  const found: Record<string, string>[] = [];
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) node.forEach(walk);
    else if (node !== null && typeof node === "object") {
      const target = (node as { target?: Record<string, string> }).target;
      if (target !== undefined) found.push(target);
      Object.values(node).forEach(walk);
    }
  };
  walk(panel);
  return found;
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("two shows of one title, Chernobyl's shape", () => {
  it("opens each card's own panel, by the id that card serves", () => {
    const first = tapped(filed);
    const second = tapped(flying);
    expect(first.address).not.toBe(second.address);
    expect(first.panel).not.toBeNull();
    expect(second.panel).not.toBeNull();
    // EACH PANEL WEARS ITS OWN CARD'S STAGE: the filed season is not the episode in flight.
    expect(first.panel?.puce).not.toEqual(second.panel?.puce);
  });

  it("names the follow of the second show alone, by its key, never the removed one's by the shared title", () => {
    const keysOf = (panel: PanelDescriptor | null) =>
      targets(panel).map((target) => target["follow-key"]).filter((key) => key !== undefined && key !== "");
    expect(keysOf(tapped(flying).panel)).toContain("tvdb:2");
    expect(keysOf(tapped(filed).panel)).not.toContain("tvdb:2");
  });
});

describe("a follow addressed in a typed address", () => {
  it("is not held by its title: `?panel=follow:<title>` opens nothing", () => {
    expect(holderFor("follow")?.(TITLE, cache) ?? false).toBe(false);
  });

  it("is held by its key: `?panel=follow:tvdb:2` opens that follow", () => {
    expect(holderFor("follow")?.("tvdb:2", cache)).toBe(true);
    expect(producerFor("follow")?.("tvdb:2", cache)?.address).toBe("follow:tvdb:2");
  });

  it("is not held by the key of a follow nobody serves any more", () => {
    expect(holderFor("follow")?.("tvdb:1", cache)).toBe(false);
  });
});

describe("a follow whose one card waits to be taken", () => {
  it("leads to that card's journey, by the id the card serves", () => {
    const journeys = targets(producerFor("follow")?.("tmdb:3", cache) ?? null)
      .map((target) => target.journey).filter((journey) => journey !== undefined);
    expect(journeys).toContain("wanted-searching");
  });
});
