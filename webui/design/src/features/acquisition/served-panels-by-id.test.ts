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
import { holderFor, needsFor, producerFor, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { queueKey, stagingKey } from "../../lib/queue";
import { membershipByRefQuery } from "../../lib/membership";
import { followsQuery, incompleteShowsQuery } from "./queries";
import { mediumCardMarkup } from "./card-markup";
import { followFacts } from "./follow-facts";
import { DECISIONS_QUERY } from "./decision-queries";
import "./panel-follow";
import "./panel-journey";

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

/** The membership read of one medium, by its identity: the title is two shows'. */
const membershipKey = (provider: "tvdb" | "tmdb", providerId: string) =>
  membershipByRefQuery({ provider, providerId }).queryKey;

/** What the cache holds: the cards in the queue, the follows, no title in the library. */
const answers = new Map<string, unknown>([
  [JSON.stringify(queueKey("")), { takeable: [waiting], inFlight: [flying], blocked: [], arrivals: [filed] }],
  [JSON.stringify(stagingKey("")), { stuck: [], moving: [], settled: [] }],
  [JSON.stringify(followsQuery().queryKey), [follow, searchingFollow]],
  [JSON.stringify(membershipKey("tvdb", "1")), { inLibrary: false, kind: "show" }],
  [JSON.stringify(membershipKey("tvdb", "2")), { inLibrary: false, kind: "show" }],
  [JSON.stringify(membershipKey("tmdb", "3")), { inLibrary: false, kind: "movie" }],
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

describe("a takeable card no tunnel carries yet", () => {
  it("addresses its panel by its acquisition's id", () => {
    expect(tapped(waiting).address).toBe("acquisition:wanted-searching");
  });
});

/**
 * A cache answering from the given reads alone.
 *
 * @param reads The answers, by key.
 * @returns The cache.
 */
function cacheOf(reads: [readonly unknown[], unknown][]): PanelCache {
  const held = new Map(reads.map(([key, answer]) => [JSON.stringify(key), answer]));
  return { held: (key: readonly unknown[]) => held.get(JSON.stringify(key)) } as unknown as PanelCache;
}

const NO_DECISIONS = { pending: [], settled: [] };

// DESIGN § 3.2 (review of torrent-mate#1416, finding 1): `ladder:<acquisitionId>`, else `ladder:<journeyId>`.
describe("the journey sheet's id", () => {
  it("is the card's acquisition's, where the card serves one", () => {
    const journeys = targets(producerFor("follow")?.("tvdb:2", cache) ?? null)
      .map((target) => target.journey).filter((journey) => journey !== undefined);
    expect(journeys).toContain("wanted-flying");
    expect(journeys).not.toContain("tunnel-flying");
  });

  it("draws the live tunnel's sheet where a closed one shares its acquisition", () => {
    const closed = { ...flying, journeyId: "tunnel-closed", release: "Closed.Release.1080p",
      ladder: [{ rung: "verified", state: "done", reason: null, at: 1 }],
      closure: { reason: "files_absent", at: 1, winner: null } } as unknown as QueueCard;
    const reads = cacheOf([
      // THE CLOSED ONE SERVED FIRST: arrivals are read before the cards in flight.
      [queueKey(""), { takeable: [], inFlight: [flying], blocked: [], arrivals: [closed] }],
      [stagingKey(""), { stuck: [], moving: [], settled: [] }],
      [DECISIONS_QUERY.queryKey, NO_DECISIONS],
      [["/api/v1/acquisition/journeys", "wanted-flying"], [{ rung: "downloading", state: "current", reason: null, at: 1 }]],
    ]);
    const live = producerFor("ladder")?.("wanted-flying", cacheOf([
      [queueKey(""), { takeable: [], inFlight: [flying], blocked: [], arrivals: [] }],
      [stagingKey(""), { stuck: [], moving: [], settled: [] }],
      [DECISIONS_QUERY.queryKey, NO_DECISIONS],
      [["/api/v1/acquisition/journeys", "wanted-flying"], [{ rung: "downloading", state: "current", reason: null, at: 1 }]],
    ]));
    expect(live).not.toBeNull();
    expect(JSON.stringify(producerFor("ladder")?.("wanted-flying", reads))).not.toContain("Closed.Release.1080p");
    expect(producerFor("ladder")?.("wanted-flying", reads)).toEqual(live);
  });
});

// REVIEW OF torrent-mate#1416, finding 4: a staged card's sheet reopens cold by its id.
describe("the journey sheet of a staged card", () => {
  const staged = {
    title: "Staged", kind: "movie", ids: { tmdb: 5 }, poster: null, season: null, episode: null,
    journeyId: "tunnel-staged", acquisitionId: null, mediaId: "0123456789abcdef",
    ladder: [{ rung: "sorted", state: "current", reason: null, at: 1 }],
  } as unknown as QueueCard;
  const reads = cacheOf([
    [queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] }],
    [stagingKey(""), { stuck: [], moving: [], settled: [staged] }],
    [DECISIONS_QUERY.queryKey, NO_DECISIONS],
    [["/api/v1/acquisition/journeys", "tunnel-staged"], [{ rung: "downloading", state: "current", reason: null, at: 1 }]],
  ]);

  it("is held by its tunnel's id", () => {
    expect(holderFor("ladder")?.("tunnel-staged", reads)).toBe(true);
  });

  it("names the staged card's title", () => {
    expect(producerFor("ladder")?.("tunnel-staged", reads)?.title).toBe("Staged");
  });
});

// REVIEW OF torrent-mate#1416, finding 3: the release line is the card's or its own decision's, never a
// settled decision of the same title.
describe("the journey sheet's release", () => {
  it("is never a same-titled medium's settled decision's folder", () => {
    const FOREIGN = "Chernobyl.S01.FOREIGN.1080p";
    const reads = cacheOf([
      [queueKey(""), { takeable: [], inFlight: [flying], blocked: [], arrivals: [] }],
      [stagingKey(""), { stuck: [], moving: [], settled: [] }],
      [DECISIONS_QUERY.queryKey, { pending: [], settled: [{ folder: FOREIGN, title: TITLE, journeyId: "tunnel-other",
        choice: { title: TITLE }, at: 1 }] }],
      [["/api/v1/acquisition/journeys", "wanted-flying"], [{ rung: "downloading", state: "current", reason: null, at: 1 }]],
    ]);
    const sheet = producerFor("ladder")?.("wanted-flying", reads);
    expect(sheet).not.toBeNull();
    expect(JSON.stringify(sheet)).not.toContain(FOREIGN);
  });
});

// REVIEW OF torrent-mate#1416, finding 5 (dev audit 2, E5): the facts a card's panel redraws on read the closure
// off the queue held now, not off the card the panel opened on.
describe("a card's tunnel closing under its open panel", () => {
  it("is a closure the facts read off the queue's new answer", () => {
    const target = { title: TITLE, own: (one: QueueCard) => one.journeyId === "tunnel-flying", card: flying };
    const closedNow = { ...flying, closure: { reason: "files_absent", at: 2, winner: null } } as unknown as QueueCard;
    const after = cacheOf([
      [queueKey(""), { takeable: [], inFlight: [], blocked: [closedNow], arrivals: [] }],
      [stagingKey(""), { stuck: [], moving: [], settled: [] }],
      [followsQuery().queryKey, [follow]],
      [membershipKey("tvdb", "2"), { inLibrary: false, kind: "show" }],
      [incompleteShowsQuery.queryKey, []],
    ]);
    expect(followFacts(target, after)?.closure).toBe(TITLE);
  });
});

// REVIEW OF torrent-mate#1416, finding 6: an acquiring follow whose journey nothing held names leads to
// nothing, never to « Rechercher maintenant » — its grab runs already.
describe("an acquiring follow with no journey held", () => {
  it("offers no search act", () => {
    const acquiring = { ...follow, status: "acquiring" };
    const reads = cacheOf([
      [followsQuery().queryKey, [acquiring]],
      [membershipKey("tvdb", "2"), { inLibrary: false, kind: "show" }],
      [incompleteShowsQuery.queryKey, []],
    ]);
    const acts = targets(producerFor("follow")?.("tvdb:2", reads) ?? null);
    expect(acts.some((target) => target.sheetprim !== undefined)).toBe(false);
  });
});

// REVIEW OF torrent-mate#1416, findings 4 and 6: a panel opened cold reads the queue AND the staging its cards
// are served in, before it draws « Voir le parcours » or a staged card's sheet.
describe("the reads a panel opened cold waits for", () => {
  it.each([
    ["follow", "tvdb:2"],
    ["media", TITLE],
    ["ladder", "wanted-flying"],
  ])("include the queue and the staging, for `%s:`", (kind, subject) => {
    const keys = needsFor(kind, subject).map((need) => JSON.stringify(need.queryKey));
    expect(keys).toContain(JSON.stringify(queueKey("")));
    expect(keys).toContain(JSON.stringify(stagingKey("")));
  });
});

// REVIEW OF torrent-mate#1416, finding 6: a follow whose only card is staged leads to that card's journey.
describe("a follow whose one card stands in staging", () => {
  it("leads to that card's journey, read off the staging", () => {
    const stagedCard = { ...flying, acquisitionId: null, journeyId: "tunnel-staged-flying", mediaId: "fedcba9876543210",
      ladder: [{ rung: "sorted", state: "current", reason: null, at: 1 }] } as unknown as QueueCard;
    const reads = cacheOf([
      [queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] }],
      [stagingKey(""), { stuck: [], moving: [], settled: [stagedCard] }],
      [followsQuery().queryKey, [{ ...follow, status: "acquiring" }]],
      [membershipKey("tvdb", "2"), { inLibrary: false, kind: "show" }],
      [incompleteShowsQuery.queryKey, []],
    ]);
    const journeys = targets(producerFor("follow")?.("tvdb:2", reads) ?? null)
      .map((target) => target.journey).filter((journey) => journey !== undefined);
    expect(journeys).toContain("tunnel-staged-flying");
  });
});

// THE AUDITOR'S ROUND 2 ON torrent-mate#1416, point 2: an id no card and no decision serves opens nothing — the
// host then says so (`app/cold-id-address-said.test.ts`) — never a sheet with an empty title.
describe("a journey sheet's id nobody serves", () => {
  it("produces no sheet, its reads landed", () => {
    const reads = cacheOf([
      [queueKey(""), { takeable: [], inFlight: [], blocked: [], arrivals: [] }],
      [stagingKey(""), { stuck: [], moving: [], settled: [] }],
      [DECISIONS_QUERY.queryKey, NO_DECISIONS],
      [["/api/v1/acquisition/journeys", "wanted-gone"], []],
    ]);
    expect(producerFor("ladder")?.("wanted-gone", reads)).toBeNull();
  });
});

// THE AUDITOR'S ROUND 2 ON torrent-mate#1416, answer a: the server serves a closed tunnel's card (arrivals, until
// seen) beside its acquisition's fresh card, ONE acquisitionId (read_model.py:1215-1239). The card panel and the
// sheet read it by ONE rule, the live card first.
describe("two cards of one acquisition, a closed tunnel served first", () => {
  const closed = { ...waiting, journeyId: "tunnel-closed", release: "Closed.Release.1080p",
    ladder: [{ rung: "verified", state: "done", reason: null, at: 1 }],
    closure: { reason: "files_absent", at: 1, winner: null } } as unknown as QueueCard;
  const reads = cacheOf([
    [queueKey(""), { takeable: [waiting], inFlight: [], blocked: [], arrivals: [closed] }],
    [stagingKey(""), { stuck: [], moving: [], settled: [] }],
    [followsQuery().queryKey, [searchingFollow]],
    [membershipKey("tmdb", "3"), { inLibrary: false, kind: "movie" }],
    [incompleteShowsQuery.queryKey, []],
  ]);

  it("opens the live card's panel by the acquisition's id, never the closed one's", () => {
    const panel = producerFor("acquisition")?.("wanted-searching", reads);
    expect(panel).not.toBeNull();
    expect(panel?.puce?.[1]).not.toBe(i18next.t("surfaces.ladder.closed"));
  });
});
