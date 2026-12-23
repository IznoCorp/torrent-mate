// The follow panel's acts carry the ids their cards serve, and are not offered without them (served-state P1).
//
// WHAT MAKES THIS NON-VACUOUS. The facts are read from a queue held in the cache, as the panel reads
// them, and the act is read off the descriptor's own target. « Récupérer maintenant » is offered on one
// takeable card with the ids it serves; two cards of one title that serve different acquisitions leave
// it unoffered (no title picks between them), and so does a card that serves no acquisition at all.
import { describe, expect, it, vi } from "vitest";
import type { QueueCard } from "../../lib/engine-queue";
import type { PanelCache } from "../../ui/panel/contract";
import { followFacts } from "./follow-facts";
import { primaryAction } from "./follow-actions";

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
// THE FACTS READ THE TAKEABLE LIST FROM THE QUEUE NOW, as the panel does.
const now = vi.hoisted(() => ({ takeable: [] as unknown[] }));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueKey: (scenario: string) => ["queue", scenario],
  queueNow: () => ({ takeable: now.takeable, blocked: [], stuck: [], moving: [], settled: [], inFlight: [] }),
}));
vi.mock("../../lib/held-identity", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/held-identity")>()),
  heldIdentity: () => undefined,
}));

const TITLE = "Lucky";

/** A film waiting to be taken, as the server serves its card. */
function takeable(acquisitionId: string | null, tmdb: string): QueueCard {
  return {
    title: TITLE, kind: "movie", ids: { tmdb }, poster: null, season: null, episode: null,
    journeyId: null, acquisitionId, mediaId: null, ladder: [],
  } as unknown as QueueCard;
}

/** What the panel reads: the queue holding these cards in « À récupérer », no follow, no library. */
function cacheOf(cards: QueueCard[]): PanelCache {
  now.takeable = cards;
  const queue = { takeable: cards, inFlight: [], blocked: [], arrivals: [] };
  return {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false, kind: "movie" }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  } as PanelCache;
}

/** The primary act the panel leads with over these cards, or null where it leads with none. */
function leading(cards: QueueCard[]) {
  const facts = followFacts(TITLE, cacheOf(cards));
  if (facts === null) throw new Error("the panel read nothing");
  return primaryAction(facts);
}

describe("« Récupérer maintenant » on the follow panel", () => {
  it("carries the follow's key and the card's own acquisition", () => {
    const act = leading([takeable("wanted-1", "11")]);
    expect(act).not.toBeNull();
    expect(act?.target).toMatchObject({ take: TITLE, "follow-key": "tmdb:11", "acquisition-id": "wanted-1" });
  });

  it("is not offered when two cards of the title serve two acquisitions", () => {
    const act = leading([takeable("wanted-1", "11"), takeable("wanted-2", "11")]);
    expect(act).not.toBeNull();
    expect(act?.target?.take).toBeUndefined();
  });

  it("is not offered for a card that serves no acquisition", () => {
    // NO ACT AT ALL (served-state P2): the medium has no journey to show, and no take is offered.
    expect(leading([takeable(null, "11")])).toBeNull();
  });
});
