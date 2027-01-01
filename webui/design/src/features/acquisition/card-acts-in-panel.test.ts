// No card of « Suivis », « En cours » nor « À traiter » holds an act, and each act a card asks is in its panel, among the
// first, once (the operator, 2027-01-01: « les boutons d'action, ils sont dans le panneau bas qui s'ouvre »).
//
// WHAT MAKES THIS NON-VACUOUS. The verbs the Admin is offered are written by hand, state by state: an act that left both
// the card and the panel would fail here. Every state is then read again for each kind of account, the card's markup
// and the panel really produced: a button drawn on a card, an act lost, doubled, or offered under the seasons fails.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { QueueCard } from "../../lib/engine-queue";
import type { Schemas } from "../../lib/contract-schemas";
import type { Right, Rights } from "../../lib/rights";
import type { Action, PanelBlock, PanelCache } from "../../ui/panel/contract";
import type { CardList, MediumCard } from "./card-markup";
import type { Follow } from "./types";

const held = vi.hoisted(() => ({ queue: {} as Record<string, unknown[]>, rights: undefined as unknown }));
vi.mock("../../lib/shell-doors", () => ({
  icons: new Proxy({}, { get: (_, name) => String(name) }),
  bridge: { back: () => undefined },
  panel: undefined, screens: undefined, toast: { show: () => undefined }, redraw: () => undefined,
}));
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", scen: "" }),
  useStoreContent: () => 0,
  store: { read: () => ({ state: { scen: "" } }), touch: () => undefined },
}));
vi.mock("../../lib/queue", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/queue")>()),
  queueNow: () => ({ takeable: [], blocked: [], stuck: [], moving: [], settled: [], inFlight: [], ...held.queue }),
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  heldRights: () => held.rights,
}));

const { rightsOf } = await import("../../lib/rights");
const { producerFor } = await import("../../ui/panel/contract");
const { mediumCardMarkup } = await import("./card-markup");
const { lostSeedCardMarkup, outageCardMarkup, triggerHoldCardMarkup } = await import("./no-medium-cards");
await import("./panel-follow");
await import("./panel-no-medium");

const TITLE = "The Invented Kitchen";
const ME = "me";
const RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"];

/** The ladder of a journey standing on one rung. */
const standingOn = (rung: string, more: Record<string, unknown> = { state: "now" }) =>
  RUNGS.map((name, index) => ({ rung: name, state: index < RUNGS.indexOf(rung) ? "done" : "pending", ...(name === rung ? more : {}) }));

/** A card of the show's second season, asked by the reader. */
const card = (more: Record<string, unknown>): QueueCard => ({
  title: TITLE, kind: "show", ids: { tvdb: 9001 }, season: 2, episode: null, poster: null,
  journeyId: "tunnel-2", acquisitionId: "wanted-2", mediaId: "folder-2",
  requester: { name: "Me", via: "follow" }, requesters: [{ id: ME, name: "Me", via: "follow" }], ladder: standingOn("downloading"), ...more,
} as unknown as QueueCard);

const failed = (code: string | null, more: Record<string, unknown> = {}) => card({
  failedStep: "scrape", failedReason: code === null ? null : { code, params: { name: TITLE } },
  ladder: standingOn("identified", { state: "blocked", reason: "step_error", resumes: "hand" }), ...more,
});
const plex = (match: Record<string, unknown>) => card({
  plexMatch: { title: "Another Kitchen", ids: { tvdb: 9002 }, heldIds: { tvdb: 9001 }, ...match },
  ladder: standingOn("verified", { state: "blocked", reason: "plex_match", resumes: "hand" }),
});
const blocked = (reason: string, more: Record<string, unknown> = {}) => card({
  ladder: standingOn("arrived", { state: "waiting", reason, resumes: "auto", ...more }),
});
const refused = (searchRefusals: Record<string, unknown>, more: Record<string, unknown> = {}) => card({
  journeyId: null, mediaId: null, foundNothing: true, allFiltered: true,
  searchRefusals: { rawCount: 3, causes: [{ cause: "language", count: 3 }], acceptedAudio: ["VF"], ...searchRefusals },
  ladder: standingOn("searched", { state: "blocked", reason: "below_profile", resumes: "hand" }), ...more,
});

/** Each stopped card, and the verbs its panel leads the Admin with. */
const STOPPED: [string, QueueCard, string[]][] = [
  ["a failed step", failed(null), ["journey-requeue", "journey-abandon"]],
  ["a film no source dates", failed("step.scrape.no_year", { kind: "movie", ids: { tmdb: 7 }, season: null }), ["journey-requeue", "journey-abandon"]],
  ["a match to confirm", plex({}), ["plex-confirm", "plex-correct", "journey-requeue"]],
  ["the right match under another title", plex({ titleSuspect: true }), ["plex-confirm"]],
  ["a folder Plex shows no item for", plex({ found: false }), ["plex-correct", "journey-requeue", "plex-abandon"]],
  ["a folder no section of Plex covers", plex({ found: false, noSection: true }), ["journey-requeue", "plex-abandon"]],
  ["an identification to settle", card({ ladder: standingOn("identified", { state: "blocked", reason: "ambiguous", resumes: "hand" }) }), ["resolution"]],
  ["a tracker's outage", blocked("tracker_unreachable", { tracker: "alpha" }), ["go"]],
  ["a full library", blocked("library_full", { size: 1 }), ["go"]],
  ["a dependency that does not answer", blocked("provider_unreachable", { provider: "tmdb" }), ["go"]],
  ["a closed tunnel", card({ closure: { reason: "files_absent", at: 1, winner: null } }), ["closure-seen"]],
  ["a closed card no journey serves", card({ journeyId: null, mediaId: null, closure: { reason: "files_absent", at: 1, winner: null } }), ["mediasheet"]],
  ["every release refused by the profile", refused({}), ["profile"]],
  ["every release refused, asked once", refused({}, { requester: { name: "Me", via: "request" }, requesters: [{ id: ME, name: "Me", via: "request" }] }),
    ["profile", "request-drop"]],
  ["no pack, its episodes apart", refused({ episodesAlone: { found: [1], missing: [2], causes: [], byEpisodesAt: 1 } }), ["season-episodes", "episode-set-aside"]],
];

/** Each moving card, and the verbs its panel leads the Admin with. */
const MOVING: [string, QueueCard, string[]][] = [
  ["a download", card({}), []],
  ["a download removed from the client", card({ ladder: standingOn("downloading", { state: "now", download: { state: "removed" } }) }), ["search-again"]],
  ["a copy under way", card({ ladder: standingOn("shelved", { state: "now", filing: { act: "copy", done: 1, total: 2 } }) }), ["journey-abandon"]],
  ["a request nothing was taken for", card({
    journeyId: null, mediaId: null, requester: { name: "Me", via: "request" }, requesters: [{ id: ME, name: "Me", via: "request" }], ladder: standingOn("searched"),
  }), ["request-drop"]],
  ["another film than the one asked for", card({ kind: "movie", ids: { tmdb: 7 }, season: null, askedFor: "Another", askedForIds: { tmdb: 8 } }), ["follow"]],
];

/** An account holding the rights given. */
const account = (id: string, kind: "admin" | "ordinary", ...rights: Right[]): Rights => rightsOf({
  id, name: id, email: `${id}@example.invalid`, avatar: "",
  role: { id: "r", name: "r", kind, rights, bypassesRights: kind === "admin" } as unknown as Schemas["Role"],
  signInKind: "plex", language: "fr", forbiddenWrites: [],
} as never);
const ADMIN = account(ME, "admin");
const MEMBER: Right[] = ["acquisition.request", "acquisition.follow", "acquisition.pilot.own", "acquisition.quality.own", "acquisition.pause.own"];
const ACCOUNTS: [string, Rights][] = [
  ["the Admin", ADMIN],
  ["a member who asked for it", account(ME, "ordinary", ...MEMBER)],
  ["a member who only sees it", account("other", "ordinary", ...MEMBER, "acquisition.see.others")],
  ["a guest", account("guest", "ordinary", "acquisition.see.others")],
];

/** What the panels read: one list of the queue, and the follows. */
function cacheOf(list: "blocked" | "inFlight", one: QueueCard | null, follows: Follow[] = []): PanelCache {
  held.queue = one === null ? {} : { [list]: [one] };
  const queue = { arrivals: [], inFlight: [], blocked: [], takeable: [], ...held.queue };
  return {
    held: <Result>(key: readonly unknown[]) => {
      const address = String(key[0]);
      if (address === "/api/v1/acquisition/to-handle") return queue as Result;
      if (address === "/api/v1/acquisition/followed") return (key[2] === "completeness" ? undefined : follows) as Result;
      if (address === "/api/v1/decisions/") return { pending: [], settled: [] } as Result;
      if (address.includes("incomplete")) return [] as Result;
      if (address.includes("membership")) return { inLibrary: false, kind: one?.kind ?? "show" } as Result;
      return undefined;
    },
  };
}

type Acts = Extract<PanelBlock, { type: "actions" }>;
const verbOf = (act: Action): string => Object.keys(act.target ?? {})[0] ?? "";

/** The panel's blocks of acts, each as its verbs. */
function blocksOf(kind: string, subject: string, cache: PanelCache): string[][] {
  return (producerFor(kind)!(subject, cache)?.blocs ?? []).filter((block): block is Acts => block?.type === "actions")
    .map((block) => block.actions.filter((act): act is Action => act != null).map(verbOf));
}

/** The buttons of a card beside its poster and its body. */
const controlsOf = (markup: string): string[] => [...markup.matchAll(/<(?:button|a|input)\s(?:"[^"]*"|[^">])*>/g)]
  .map(([tag]) => tag).filter((tag) => !/data-part="card\/(?:poster|folder|body)"/.test(tag));

/** The body's address, as the panel's kind and subject. */
function opened(markup: string): [string, string] {
  const address = /data-part="card\/body" data-panel="([^"]+)"/.exec(markup)?.[1] ?? "";
  return [address.slice(0, address.indexOf(":")), address.slice(address.indexOf(":") + 1)];
}

const drawn = (one: unknown, list: CardList) => mediumCardMarkup(one as MediumCard, { list });

beforeEach(async () => {
  held.rights = ADMIN;
  await i18next.changeLanguage("fr");
});

describe.each([["stopped", "blocked", STOPPED], ["moving", "inFlight", MOVING]] as const)("a card of the %s list", (list, queue, cards) => {
  it.each(cards)("%s: holds no button, and its panel leads with its acts", (_, one, verbs) => {
    const markup = drawn(one, list);
    expect(controlsOf(markup)).toEqual([]);
    const [first = []] = blocksOf(...opened(markup), cacheOf(queue, one));
    for (const verb of verbs) expect(first).toContain(verb);
    // WHAT SETTLES LEADS, in the card's order; what takes away ends the block.
    expect(first.filter((verb) => verbs.includes(verb))).toEqual(verbs);
  });

  it.each(ACCOUNTS)("offers %s no act twice, and none of them after the others", async (_, rights) => {
    const { todoActs } = await import("./todo-acts");
    const { nowActs } = await import("./now-acts");
    held.rights = rights;
    for (const [name, one] of cards) {
      const asked = (list === "stopped" ? todoActs(one, rights) : nowActs(one, [], rights))
        .map((act) => Object.keys(act.attributes ?? {})[0].replace("data-", ""));
      const blocks = blocksOf(...opened(drawn(one, list)), cacheOf(queue, one));
      const offered = blocks.flat();
      expect(asked.filter((verb) => blocks[0]?.includes(verb) !== true), name).toEqual([]);
      expect(offered.filter((verb, at) => offered.indexOf(verb) !== at), name).toEqual([]);
    }
  });
});

describe("a follow's row", () => {
  const LEA = { id: "lea", name: "Léa" };
  const MINE = { id: ME, name: "Me" };
  const follow = (more: Partial<Follow>): Follow => ({
    title: TITLE, kind: "show", year: 2021, status: "pending", showStatus: "Continuing", addedAt: 1_700_000_000, nextAirDate: null,
    searches: 3, fresh: false, ids: { tvdb: 9001 }, poster: null, requesters: [MINE], ...more,
  } as Follow);
  const REFUSED = { rawCount: 3, causes: [{ cause: "language", count: 3 }], acceptedAudio: ["VF"] } as Schemas["SearchRefusals"];
  const member = account(ME, "ordinary", ...MEMBER, "acquisition.see.others");

  it.each([
    ["somebody else's", follow({ requesters: [LEA] }), "follow"],
    ["paused for oneself alone", follow({ requesters: [MINE, LEA], keptGoingBy: [LEA], paused: false, ownPaused: true }), "pause-own"],
    ["every release refused by its profile", follow({ allFiltered: true, searchRefusals: REFUSED }), "profile"],
    ["answered by another film", follow({ kind: "movie", ids: { tmdb: 7 }, answeredBy: "Another" }), "follow"],
  ] as [string, Follow, string][])("%s: its panel leads with its act", (_, one, verb) => {
    held.rights = member;
    const offered = blocksOf("follow", one.kind === "movie" ? "tmdb:7" : "tvdb:9001", cacheOf("inFlight", null, [one]));
    expect(offered[0][0]).toBe(verb);
    expect(offered.flat().filter((other) => other === verb)).toHaveLength(1);
  });

  it("says who follows it and since when in its panel, whole", () => {
    held.rights = member;
    const one = follow({ requesters: [LEA, MINE] });
    const notes = (producerFor("follow")!("tvdb:9001", cacheOf("inFlight", null, [one]))?.blocs ?? [])
      .flatMap((block) => (block?.type === "note" ? [String(block.text)] : []));
    expect(notes.some((text) => text.includes("Léa") && text.includes("3 recherches"))).toBe(true); // french-ok: rendered copy asserted
  });
});

// THE ROW CUTS ITS REASON AFTER A LINE: what it cut was said nowhere else for a follow that waits.
describe("the reason of a follow's row", () => {
  it.each([
    ["found nothing", { allFiltered: false }],
    ["refused by the profile", { allFiltered: true }],
    ["refused for its language", { allFiltered: true, searchRefusals: { rawCount: 3, causes: [{ cause: "language", count: 3 }], acceptedAudio: ["VF"] } }],
    ["asks counted", { status: "unverified", askCounts: { foundNothing: 18, allFiltered: 0, never: 0 } as never }],
    ["a pick not taken", { pickHeld: "over_size" }],
  ] as [string, Partial<Follow>][])("is whole in its panel: %s", async (_, more) => {
    const { followReasons } = await import("./follow-caption");
    const one = { title: TITLE, kind: "show", year: 2021, status: "pending", showStatus: "Continuing", addedAt: 1_700_000_000,
      nextAirDate: null, searches: 3, fresh: false, ids: { tvdb: 9001 }, poster: null, requesters: [{ id: ME, name: "Me" }], ...more } as Follow;
    const said = (producerFor("follow")!("tvdb:9001", cacheOf("inFlight", null, [one]))?.blocs ?? [])
      .flatMap((block) => (block?.type === "note" ? [String(block.text)] : []));
    const reasons = followReasons(one, undefined);
    expect(reasons.length).toBeGreaterThan(0);
    for (const reason of reasons) expect(said.filter((text) => text.includes(reason)), reason).toHaveLength(1);
  });
});

describe("a card that stands for no medium", () => {
  const OUTAGE = { tracker: "alpha", since: 1_700_000_000, waiting: 2 };
  const LOST = { infoHash: "a".repeat(40), title: "A.Lost.Seed", tracker: "alpha", since: 1_700_000_000, filesBack: false };
  const HOLD = { reason: "person", waiting: 1 } as const;
  const served = (key: readonly unknown[]) => (String(key[0]).endsWith("/to-handle")
    ? { arrivals: [], blocked: [], takeable: [], outages: [OUTAGE], inFlight: [card({ ladder: standingOn("arrived", { state: "pending" }) })] }
    : String(key[0]).endsWith("/pipeline/status") ? { watcherEnabled: false, watcherConfigured: true } : undefined);
  const cache: PanelCache = { held: <Result>(key: readonly unknown[]) => served(key) as Result };

  it.each([
    ["a tracker that does not answer", outageCardMarkup(OUTAGE as never), "outage"],
    ["the trigger turned off", triggerHoldCardMarkup(HOLD), "trigger-hold"],
  ])("%s: holds no button, and opens the panel that says it whole with its door", (_, markup, kind) => {
    expect(controlsOf(markup)).toEqual([]);
    const [panelKind, subject] = opened(markup);
    expect(panelKind).toBe(kind);
    const panel = producerFor(kind)!(subject, cache);
    const reason = /data-part="card\/reason">([^<]*)</.exec(drawnAgain(kind))?.[1].replaceAll("&#39;", "'");
    expect(panel?.blocs?.[0]).toEqual({ type: "note", text: reason });
    expect(blocksOf(kind, subject, cache)).toEqual([["go"]]);
  });

  /** The card's markup in the language read. */
  const drawnAgain = (kind: string) => (kind === "outage" ? outageCardMarkup(OUTAGE as never) : triggerHoldCardMarkup(HOLD));

  it("a torrent whose files are gone holds no button, and opens its torrent's panel", () => {
    const markup = lostSeedCardMarkup(LOST as never);
    expect(controlsOf(markup)).toEqual([]);
    expect(opened(markup)).toEqual(["torrent", `${LOST.infoHash}:alpha`]);
  });
});
