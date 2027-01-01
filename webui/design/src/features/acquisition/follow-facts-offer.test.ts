// A season asked once is offered « Suivre », and still is once its request was removed (row 627).
//
// WHAT MAKES THIS NON-VACUOUS. `followFacts` reads the card from a queue held in the cache: the same
// card, with the same ids and nobody following the show, is offered the follow under `request` and
// `requestRemoved`, and not under `follow` — so only the requester's `via` moves the offer.
import { describe, expect, it, vi } from "vitest";
import type { QueueCard } from "../../lib/engine-queue";
import type { PanelCache } from "../../ui/panel/contract";
import { primaryAction, secondaryActions } from "./follow-actions";
import { followFacts, type MediumTarget } from "./follow-facts";

vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: undefined, redraw: () => undefined,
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
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));

const TITLE = "Chernobyl";
const IDS = { tvdb: "360893", tmdb: "87108" };

/** A season's card in flight, asked as `via` says. */
function asked(via: string): QueueCard {
  return {
    title: TITLE, kind: "show", ids: IDS, poster: null, season: 1, episode: null, journeyId: null,
    acquisitionId: "a1", mediaId: null, requester: { name: "Iznogoud", via },
    requesters: [{ id: "o", name: "Iznogoud", via }],
    ladder: [{ rung: "grabbed", state: "done", reason: null, at: 1 }, { rung: "downloading", state: "now", reason: null, at: 2 }],
  } as unknown as QueueCard;
}

/** What the panel reads: the queue holding this card in « En cours », no follow, a library that does not know it. */
function cacheOf(card: QueueCard): PanelCache {
  const queue = { takeable: [], inFlight: [card], blocked: [], arrivals: [] };
  return {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false, kind: "show" }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  } as PanelCache;
}

describe("the follow offered on a season asked once", () => {
  it.each(["request", "requestRemoved"])("is offered under %s", (via) => {
    expect(followFacts({ title: TITLE, own: () => true }, cacheOf(asked(via)))?.followOffer).toEqual(IDS);
  });

  it("is not offered on a follow", () => {
    expect(followFacts({ title: TITLE, own: () => true }, cacheOf(asked("follow")))?.followOffer).toBeNull();
  });
});

describe("a title of a catalogue's list nobody asked for", () => {
  const EMPTY = { takeable: [], inFlight: [], blocked: [], arrivals: [] };
  /** The panel's facts of a title, over this membership and this queue. */
  const facts = (kind: string, inLibrary: boolean, queue: unknown = EMPTY) => {
    const target: MediumTarget = { title: TITLE, own: (card) => card.title === TITLE, follow: null, identity: { ids: { tmdb: "7" }, kind } };
    const cache = {
      held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue ?? undefined
        : JSON.stringify(key).includes("membership") ? { inLibrary, kind: null }
        : /status|season|media/i.test(JSON.stringify(key)) ? undefined : []) as Result,
    } as PanelCache;
    return followFacts(target, cache)!;
  };

  it.each([["movie", "movie"], ["show", undefined]])("is asked for from its panel, a %s by its own verb", (kind, fkind) => {
    const lead = primaryAction(facts(kind, false))!;
    expect(lead.target).toEqual({ follow: TITLE, "follow-ids": JSON.stringify({ tmdb: "7" }), ...(fkind ? { fkind } : {}) });
    expect(secondaryActions(facts(kind, false)).some((act) => act?.target?.mediasheet === TITLE)).toBe(true);
  });

  it("is read by the kind its address names, never as a film for want of a word", () => {
    expect(facts("show", false).isFilm).toBe(false);
  });

  it.each([["is held", true, EMPTY], ["is on its way", false, { ...EMPTY, inFlight: [asked("request")] }], ["has its queue unread", false, null]])(
    "is not asked for again while it %s", (_, inLibrary, queue) => {
      expect(facts("show", inLibrary, queue).absent).toBeNull();
    });
});
