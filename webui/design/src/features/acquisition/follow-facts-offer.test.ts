// A season asked once is offered « Suivre », and still is once its request was removed (row 627).
//
// WHAT MAKES THIS NON-VACUOUS. `followFacts` reads the card from a queue held in the cache: the same
// card, with the same ids and nobody following the show, is offered the follow under `request` and
// `requestRemoved`, and not under `follow` — so only the requester's `via` moves the offer.
import { describe, expect, it, vi } from "vitest";
import type { QueueCard } from "../../lib/engine-queue";
import type { PanelCache } from "../../ui/panel/contract";
import { followFacts } from "./follow-facts";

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
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));
vi.mock("../../lib/held-identity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/held-identity")>()),
  heldIdentity: () => undefined,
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
    expect(followFacts(TITLE, cacheOf(asked(via)))?.followOffer).toEqual(IDS);
  });

  it("is not offered on a follow", () => {
    expect(followFacts(TITLE, cacheOf(asked("follow")))?.followOffer).toBeNull();
  });
});
