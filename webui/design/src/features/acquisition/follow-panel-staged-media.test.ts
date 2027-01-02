// The follow panel's acts on a staged medium carry the medium its facts name — the card's own `mediaId`
// where one card answers to the panel's subject, none where several cards of that title name several
// folders (row 106).
//
// WHAT MAKES THIS NON-VACUOUS. The facts are read by `followFacts` from a queue held in the cache, and
// the acts by `primaryAction` / `secondaryActions` over them, never built by hand; every `mediaId`
// differs from its card's title, so a title sent in its place is seen. Two blocked episodes of one
// series stand in « À traiter »: a panel opened on their title must not move the first one's folder
// when the second one was tapped.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import { primaryAction, secondaryActions } from "./follow-actions";
import { followFacts, type FollowFacts, type MediumTarget } from "./follow-facts";

// What `queueNow` answers: the blocked and stuck cards « Résoudre » reads.
const held = vi.hoisted(() => ({ blocked: [] as unknown[], stuck: [] as unknown[] }));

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
  queueNow: () => ({ takeable: [], blocked: held.blocked, stuck: held.stuck, moving: [], settled: [], inFlight: [] }),
}));

const TITLE = "Severance";
const FIRST = "aaaaaaaaaaaaaaaa";
const SECOND = "bbbbbbbbbbbbbbbb";
const ASIDE = "cccccccccccccccc";

/** A card of the series stopped on a step that failed, as the server serves it. */
function failed(episode: number, mediaId: string | null): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId: `tunnel-${episode}`, acquisitionId: `wanted-${episode}`, failedStep: "scrape", mediaId,
    ladder: [{ rung: "scraped", state: "blocked", reason: "step_error", at: null }],
  } as unknown as QueueCard;
}

/** A card of the series whose identity waits for a choice, as the server serves it. */
function toChoose(episode: number, mediaId: string | null): QueueCard {
  return {
    ...failed(episode, mediaId), failedStep: undefined,
    ladder: [{ rung: "identified", state: "blocked", reason: "identity_pending", resumes: "hand", at: null }],
  } as unknown as QueueCard;
}

/** A card of the series the operator set aside, its folder kept on the disk. */
function setAside(episode: number, mediaId: string | null): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId: `tunnel-${episode}`, acquisitionId: `wanted-${episode}`, mediaId,
    ladder: [{ rung: "sorted", state: "aside", reason: null, at: null }],
  } as unknown as QueueCard;
}

/** A card of the series waiting on its Plex match, no step failed, as the server serves it. */
function plexMatched(episode: number, mediaId: string | null): QueueCard {
  return {
    title: TITLE, kind: "show", ids: { tvdb: 371980 }, poster: null, season: 2, episode,
    journeyId: `tunnel-${episode}`, acquisitionId: `wanted-${episode}`, mediaId,
    plexMatch: { found: true, title: "Severance (2022)", ids: { tvdb: 371980 } },
    ladder: [{ rung: "verified", state: "blocked", reason: "plex_match", at: null }],
  } as unknown as QueueCard;
}

/** What the panel reads: the queue holding these cards, no follow, no incomplete show, no library copy. */
function cacheOf(blocked: QueueCard[], arrivals: QueueCard[] = []) {
  const queue = { takeable: [], inFlight: [], blocked, arrivals };
  return {
    held: <Result,>(key: readonly unknown[]) => (key[0] === "queue" ? queue
      : JSON.stringify(key).includes("membership") ? { inLibrary: false }
      : /status|season/i.test(JSON.stringify(key)) ? undefined : []) as Result,
  };
}

/**
 * The target a card's own panel names (`journey:<journeyId>`): that card alone, by the id it serves, and no
 * follow — the cache holds none.
 *
 * @param card The card tapped.
 * @returns The target, as the card kinds' producers resolve it.
 */
function cardPanel(card: QueueCard): MediumTarget {
  return { title: card.title, card, own: (one) => one.journeyId === card.journeyId, follow: null };
}

/** The panel's facts over a subject, as they are really read. */
function factsOf(subject: string | MediumTarget, blocked: QueueCard[], arrivals: QueueCard[] = []): FollowFacts {
  const facts = followFacts(typeof subject === "string" ? { title: subject, own: () => true, identity: { ids: { tvdb: 371980 }, kind: "show" } } : subject, cacheOf(blocked, arrivals));
  if (facts === null) throw new Error("the panel has no facts");
  return facts;
}

/** The target of the panel's act carrying a verb, wherever the panel offers it. */
function targetOf(facts: FollowFacts, verb: string): Record<string, string> | undefined {
  return [primaryAction(facts), ...secondaryActions(facts)]
    .find((act) => act?.target !== undefined && verb in act.target)?.target as Record<string, string> | undefined;
}

beforeEach(async () => {
  held.blocked = [];
  held.stuck = [];
  await i18next.changeLanguage("fr");
});

describe("the follow panel of a card in error", () => {
  it("abandons the one card's own staged medium, never its title", () => {
    const facts = factsOf(TITLE, [failed(5, FIRST)]);
    expect(facts.errorMedium).toBe(FIRST);
    expect(targetOf(facts, "journey-abandon")).toEqual({ "journey-abandon": TITLE, "staged-medium": FIRST, "journey-id": "tunnel-5" });
  });

  it("offers no « Abandonner » when two cards of its title name two folders: each card offers its own", () => {
    const facts = factsOf(TITLE, [failed(5, FIRST), failed(6, SECOND)]);
    expect(facts.errorMedium).toBeNull();
    expect(targetOf(facts, "journey-abandon")).toBeUndefined();
  });

  it("offers none over two journeys of one folder, each card its own, and names that folder from each", () => {
    const earlier = { ...failed(5, null), removalMediaId: FIRST };
    const cards = [earlier, failed(6, FIRST)];
    expect(targetOf(factsOf(TITLE, cards), "journey-abandon")).toBeUndefined();
    expect(targetOf(factsOf(cardPanel(earlier), cards), "journey-abandon"))
      .toEqual({ "journey-abandon": TITLE, "staged-medium": FIRST, "journey-id": "tunnel-5" });
  });

  it("names none when a card of its title serves none beside one that does", () => {
    expect(factsOf(TITLE, [failed(5, null), failed(6, SECOND)]).errorMedium).toBeNull();
  });
});

describe("the follow panel of a title whose cards in « À traiter » are not all in error", () => {
  const orders: [string, () => QueueCard[]][] = [
    ["the card in error first", () => [failed(5, FIRST), plexMatched(6, SECOND)]],
    ["the Plex match first", () => [plexMatched(6, SECOND), failed(5, FIRST)]],
  ];

  it.each(orders)("offers no « Abandonner » when two folders answer, %s", (_order, cards) => {
    const facts = factsOf(TITLE, cards());
    expect(facts.tunnelError).toBe(true);
    expect(facts.errorMedium).toBeNull();
    expect(targetOf(facts, "journey-abandon")).toBeUndefined();
  });

  it("states no tunnel error from the key of the Plex match, which names that card alone", () => {
    const facts = factsOf(cardPanel(plexMatched(6, SECOND)), [failed(5, FIRST), plexMatched(6, SECOND)]);
    expect(facts.tunnelError).toBe(false);
    expect(targetOf(facts, "journey-abandon")).toBeUndefined();
  });
});

describe("the follow panel of a card set aside", () => {
  it("deletes the card set aside's medium, never the one in error", () => {
    const facts = factsOf(TITLE, [failed(5, FIRST)], [setAside(7, ASIDE)]);
    expect(facts.setAsideMedium).toBe(ASIDE);
    expect(targetOf(facts, "staging-delete")).toEqual({ "staging-delete": TITLE, "staged-medium": ASIDE, "journey-id": "tunnel-7" });
  });

  it("names no staged medium when two cards set aside of its title name two folders", () => {
    const facts = factsOf(TITLE, [], [setAside(5, FIRST), setAside(6, SECOND)]);
    expect(facts.setAsideMedium).toBeNull();
    expect(targetOf(facts, "staging-delete")?.["staged-medium"]).toBe("");
  });
});

describe("the follow panel of a card to resolve", () => {
  it("resolves the one card's own staged medium", () => {
    held.stuck = [toChoose(5, FIRST)];
    const facts = factsOf(TITLE, []);
    expect(facts.resolveMedium).toBe(FIRST);
    expect(targetOf(facts, "resolution")).toEqual({ resolution: TITLE, "staged-medium": FIRST, "journey-id": facts.resolveJourney });
  });

  it("names no staged medium when a same-title card with none stands before it", () => {
    held.blocked = [toChoose(4, null)];
    held.stuck = [toChoose(5, FIRST)];
    expect(factsOf(TITLE, []).resolveMedium).toBeNull();
  });

  it("names no staged medium when two cards to resolve of its title name two folders", () => {
    held.stuck = [toChoose(5, FIRST), toChoose(6, SECOND)];
    expect(factsOf(TITLE, []).resolveMedium).toBeNull();
  });
});

describe("the follow panel of a closed card", () => {
  it("takes the medium of the card its key names, not of the first card of its title", () => {
    const closed = { ...failed(6, SECOND), closure: { reason: "files_absent", at: 1, winner: null } } as QueueCard;
    expect(factsOf(cardPanel(closed), [failed(5, FIRST), closed]).errorMedium).toBe(SECOND);
  });

  // THE LINK OF ITS NOTIFICATION OPENS IT STILL, once somebody marked it seen: the act was offered again (dev, 2026-12-31).
  it("offers « Marquer comme vu » until somebody has, and still says it is closed", () => {
    const closure = { reason: "files_absent", at: 1, winner: null };
    const unseen = { ...failed(6, SECOND), closure } as QueueCard;
    const seen = { ...unseen, closure: { ...closure, seenAt: 2 } } as QueueCard;

    expect(targetOf(factsOf(cardPanel(unseen), [unseen]), "closure-seen")).toBeDefined();
    const facts = factsOf(cardPanel(seen), []);
    expect(targetOf(facts, "closure-seen")).toBeUndefined();
    expect(facts.stage).toBe(i18next.t("surfaces.ladder.closed"));
  });
});

describe("« Abandonner » beside a closed tunnel of the same title (row 869, iii)", () => {
  // INVENTED MEDIA: an unseen closure and an open tunnel whose step failed, one title, two folders.
  const INVENTED = "The Invented Harbor";
  const CLOSED_MEDIUM = "dddddddddddddddd";
  const OPEN_MEDIUM = "eeeeeeeeeeeeeeee";

  /** A tunnel of the invented series, its step failed or its medium vanished. */
  function tunnel(episode: number, mediaId: string, closed: boolean): QueueCard {
    return {
      title: INVENTED, kind: "show", ids: { tvdb: 900001 }, poster: null, season: 1, episode,
      journeyId: `invented-${episode}`, acquisitionId: `invented-wanted-${episode}`, mediaId,
      ...(closed
        ? { closure: { reason: "files_absent", at: 1, winner: null }, ladder: [] }
        : { failedStep: "scrape", ladder: [{ rung: "scraped", state: "blocked", reason: "step_error", at: null }] }),
    } as unknown as QueueCard;
  }

  const closedOne = tunnel(1, CLOSED_MEDIUM, true);
  const openOne = tunnel(2, OPEN_MEDIUM, false);

  it("is absent from the panel addressed by the title, which reads the closure", () => {
    const facts = factsOf(INVENTED, [closedOne, openOne]);
    expect(facts.closure).toBe(INVENTED);
    expect(facts.tunnelError).toBe(true);
    expect(targetOf(facts, "journey-abandon")).toBeUndefined();
  });

  it("stays on the failed card's own panel, carrying its own staged medium", () => {
    const facts = factsOf(cardPanel(openOne), [closedOne, openOne]);
    expect(facts.closure).toBeNull();
    expect(targetOf(facts, "journey-abandon")).toEqual({ "journey-abandon": INVENTED, "staged-medium": OPEN_MEDIUM, "journey-id": openOne.journeyId });
  });
});
